from __future__ import annotations

from collections.abc import Callable, Generator
from datetime import date, datetime, timezone
import logging
import os
from pathlib import Path
import re
import time
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import (
    DEFAULT_RISK_THRESHOLDS,
    GeneratorConfig,
    RiskThresholdConfig,
    default_database_url,
)
from app.database import create_database_engine, create_schema
from app.security import LocalOperatorIdentity, require_local_operator
from app.models import (
    CrisisLabRun,
    DailyConsumption,
    DatasetMetadata,
    EvaluationRun,
    Facility,
    Medicine,
    TransferProposal,
    TransferProposalAudit,
    TransferProposalRun,
)
from app.schemas.demo import (
    DatasetProvenance,
    DemoBaselineRestoreRequest,
    DemoBaselineRestoreResponse,
    HealthResponse,
    ServiceCheck,
    SystemReadinessResponse,
)
from app.schemas.forecasting import (
    ForecastCollectionResponse,
    RiskLevel,
    StockoutRiskCollectionResponse,
    StockoutRiskDetailResponse,
)
from app.schemas.supply_intelligence import (
    ExpiryIntelligenceResponse,
    InventoryPositionCollectionResponse,
    ProcurementRecommendationsResponse,
    TransferEligibilityResponse,
    TransferOptimizationRequest,
    TransferOptimizationResponse,
)
from app.schemas.crisis_lab import (
    CrisisLabRunRequest,
    CrisisLabRunResponse,
)
from app.schemas.decision_intelligence import (
    DecisionAssistantResponse,
    DecisionQuestionRequest,
)
from app.schemas.transfer_approval import (
    TransferProposalAuditResponse,
    TransferProposalDetailResponse,
    TransferProposalGenerationRequest,
    TransferProposalGenerationResponse,
    TransferProposalListResponse,
    TransferProposalReviewRequest,
    TransferProposalStatus,
    TransferOperatorIdentityResponse,
)
from app.schemas.evaluation import (
    AblationResultsResponse,
    CrisisBenchmarkResponse,
    EvaluationRunListResponse,
    EvaluationRunRequest,
    EvaluationRunResponse,
    ForecastingComparisonResponse,
    OptimizationComparisonResponse,
)
from app.services.crisis_lab import (
    get_crisis_lab_run,
    run_crisis_lab,
)
from app.services.forecasting import evaluate_forecast_methods
from app.services.decision_intelligence import answer_decision_question
from app.services.global_resource_optimizer import get_transfer_optimization
from app.services.expiry_intelligence import get_expiry_intelligence
from app.services.inventory_position import get_inventory_positions
from app.services.procurement_intelligence import get_procurement_recommendations
from app.services.transfer_eligibility import get_transfer_eligibility
from app.services.stockout_intelligence import (
    get_forecasts,
    get_stockout_risk,
    get_stockout_risks,
)
from app.services.transfer_approval import (
    TransferWorkflowConflict,
    generate_transfer_proposals,
    get_transfer_proposal,
    get_transfer_proposal_audit,
    list_transfer_proposals,
    review_transfer_proposal,
)
from app.services.evaluation import (
    EvaluationConflict,
    get_ablation_results,
    get_crisis_benchmark,
    get_evaluation_run,
    get_forecasting_comparison,
    get_optimization_comparison,
    list_evaluation_runs,
    run_evaluation_suite,
)
from app.services.synthetic_data_generator import generate_dataset


_LOGGER = logging.getLogger(__name__)
_DEMO_DATABASE_NAME = re.compile(r"^medinexus-demo(?:-[a-zA-Z0-9_-]+)?\.db$")


def _demo_baseline_restoration_status(engine: Engine) -> tuple[bool, str]:
    if os.environ.get("MEDINEXUS_DEMO_MODE", "").strip().lower() not in {
        "1",
        "true",
        "yes",
    }:
        return False, "Disabled. Set MEDINEXUS_DEMO_MODE=1 to opt into demo-only restore."
    if (
        engine.dialect.name != "sqlite"
        or engine.url.drivername not in {"sqlite", "sqlite+pysqlite"}
        or not engine.url.database
        or engine.url.query
        or engine.url.database.casefold().startswith("file:")
    ):
        return False, "Disabled. Baseline restore requires a dedicated SQLite demo database."

    try:
        url_database_path = Path(engine.url.database)
        if not url_database_path.is_absolute():
            return False, (
                "Disabled. Baseline restore requires a canonical absolute file-backed "
                "SQLite database without URI options."
            )
        dbapi_args, dbapi_kwargs = engine.dialect.create_connect_args(engine.url)
        if (
            len(dbapi_args) != 1
            or dbapi_kwargs.get("uri", False)
            or not isinstance(dbapi_args[0], str)
            or not dbapi_args[0]
            or dbapi_args[0] == ":memory:"
            or dbapi_args[0].casefold().startswith("file:")
        ):
            return False, (
                "Disabled. Baseline restore requires a canonical absolute file-backed "
                "SQLite database without URI options."
            )
        database_path = Path(dbapi_args[0])
        if not database_path.is_absolute():
            return False, (
                "Disabled. Baseline restore requires a canonical absolute file-backed "
                "SQLite database without URI options."
            )
        database_path = database_path.resolve()
        if os.path.normcase(str(database_path)) != os.path.normcase(
            str(url_database_path.resolve())
        ):
            return False, (
                "Disabled. Baseline restore requires a canonical absolute file-backed "
                "SQLite database without URI options."
            )
    except (OSError, RuntimeError, TypeError, ValueError):
        return False, (
            "Disabled. Baseline restore requires a canonical absolute file-backed "
            "SQLite database without URI options."
        )

    allowed_database_setting = os.environ.get(
        "MEDINEXUS_DEMO_DATABASE_PATH", ""
    ).strip()
    if not allowed_database_setting:
        return False, (
            "Disabled. Set MEDINEXUS_DEMO_DATABASE_PATH to the dedicated demo "
            "database path to allow restoration."
        )
    try:
        allowed_database_path = Path(allowed_database_setting)
        if not allowed_database_path.is_absolute():
            return False, "Disabled. The allowlisted demo database path must be absolute."
        allowed_database_path = allowed_database_path.resolve()
        default_path = (
            Path(__file__).resolve().parents[1] / "data" / "medinexus.db"
        ).resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return False, "Disabled. The configured demo database path is invalid."

    normalized_database_path = os.path.normcase(str(database_path))
    normalized_allowlist_path = os.path.normcase(str(allowed_database_path))
    normalized_default_path = os.path.normcase(str(default_path))
    if (
        normalized_database_path == normalized_default_path
        or normalized_database_path != normalized_allowlist_path
        or not _DEMO_DATABASE_NAME.fullmatch(database_path.name)
    ):
        return False, (
            "Disabled for this database. It must match the explicitly allowlisted "
            "isolated SQLite medinexus-demo*.db path."
        )
    return True, (
        "Enabled for the explicitly allowlisted isolated demo database. "
        "Explicit confirmation is required; "
        "restoration is refused when proposal, CrisisLab, or evaluation history exists."
    )


def _timed_readiness_check(checker: Callable[[], str]) -> ServiceCheck:
    started = time.perf_counter()
    try:
        detail = checker()
        return ServiceCheck(
            status="healthy",
            detail=detail,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
    except Exception:
        _LOGGER.exception("MediNexus readiness probe failed")
        return ServiceCheck(
            status="unavailable",
            detail="Service check failed; see server logs for details.",
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )


def create_app(
    engine: Engine | None = None,
    risk_thresholds: RiskThresholdConfig = DEFAULT_RISK_THRESHOLDS,
) -> FastAPI:
    database_engine = engine or create_database_engine(default_database_url())
    create_schema(database_engine)
    session_factory = sessionmaker(database_engine, expire_on_commit=False)

    app = FastAPI(
        title="MediNexus AI Forecasting API",
        version="1.0.0",
        description="Synthetic-data demand forecasts and stockout decision support.",
    )
    cors_allowed_origins = tuple(
        origin.strip()
        for origin in os.environ.get("MEDINEXUS_CORS_ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cors_allowed_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Accept", "Authorization", "Content-Type"],
    )
    app.state.database_engine = database_engine

    def database_session() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    def is_synthetic_dataset(session: Session, dataset_id: str) -> bool:
        metadata = session.get(DatasetMetadata, dataset_id)
        return metadata is not None and metadata.is_synthetic

    def resolve_dataset_id(session: Session, dataset_id: str | None) -> str:
        if dataset_id is not None:
            if not is_synthetic_dataset(session, dataset_id):
                raise HTTPException(status_code=404, detail=f"Unknown dataset ID: {dataset_id}")
            return dataset_id
        metadata = session.scalars(
            select(DatasetMetadata)
            .where(DatasetMetadata.is_synthetic.is_(True))
            .order_by(DatasetMetadata.generated_at.desc())
        ).first()
        if metadata is None:
            raise HTTPException(
                status_code=503,
                detail="No synthetic dataset is available; generate one first.",
            )
        return metadata.dataset_id

    def is_synthetic_run(
        session: Session,
        run: CrisisLabRun | EvaluationRun | None,
    ) -> bool:
        return run is not None and is_synthetic_dataset(session, run.dataset_id)

    def health_snapshot() -> HealthResponse:
        api_check = ServiceCheck(
            status="healthy",
            detail="The FastAPI health endpoint is responding.",
        )
        database_check = ServiceCheck(
            status="unavailable",
            detail="Database health has not been verified.",
        )
        dataset_check = ServiceCheck(
            status="not_checked",
            detail="Dataset availability depends on database connectivity.",
        )
        provenance = None

        try:
            with session_factory() as session:
                session.execute(text("SELECT 1"))
                database_check = ServiceCheck(
                    status="healthy",
                    detail="A live database query succeeded.",
                )
                metadata = session.scalars(
                    select(DatasetMetadata)
                    .where(DatasetMetadata.is_synthetic.is_(True))
                    .order_by(DatasetMetadata.generated_at.desc())
                ).first()
                if metadata is None:
                    dataset_check = ServiceCheck(
                        status="unavailable",
                        detail="No synthetic dataset metadata is available in this database.",
                    )
                else:
                    provenance = DatasetProvenance(
                        dataset_id=metadata.dataset_id,
                        random_seed=metadata.random_seed,
                        generator_version=metadata.generator_version,
                        as_of_date=metadata.as_of_date,
                        generated_at=metadata.generated_at,
                        facility_count=metadata.facility_count,
                        medicine_count=metadata.medicine_count,
                        supplier_count=metadata.supplier_count,
                        historical_days=metadata.historical_days,
                        is_synthetic=metadata.is_synthetic,
                    )
                    dataset_check = ServiceCheck(
                        status=(
                            "healthy"
                            if metadata.is_synthetic
                            else "degraded"
                        ),
                        detail=(
                            "Synthetic dataset provenance is available."
                            if metadata.is_synthetic
                            else "The selected dataset is not marked synthetic."
                        ),
                    )
        except Exception:
            _LOGGER.exception("MediNexus health database check failed")
            database_check = ServiceCheck(
                status="unavailable",
                detail="Database is unavailable; see server logs for details.",
            )
            dataset_check = ServiceCheck(
                status="not_checked",
                detail="Dataset provenance could not be read because the database check failed.",
            )

        restore_enabled, restore_detail = _demo_baseline_restoration_status(
            database_engine
        )
        overall_status = (
            "unavailable"
            if database_check.status != "healthy"
            else "ready"
            if dataset_check.status == "healthy"
            else "degraded"
        )
        return HealthResponse(
            checked_at=datetime.now(timezone.utc).isoformat(),
            overall_status=overall_status,
            api=api_check,
            database=database_check,
            dataset=dataset_check,
            dataset_provenance=provenance,
            demo_baseline_restore_enabled=restore_enabled,
            demo_baseline_restore_detail=restore_detail,
        )

    @app.get("/health", response_model=HealthResponse)
    def health_endpoint() -> HealthResponse:
        return health_snapshot()

    @app.get("/api/v1/readiness", response_model=SystemReadinessResponse)
    def readiness_endpoint() -> SystemReadinessResponse:
        health = health_snapshot()
        not_checked = ServiceCheck(
            status="not_checked",
            detail="A dataset is required before this service can be probed.",
        )
        forecasting_check = not_checked
        optimizer_check = not_checked
        crisis_check = not_checked
        evaluation_check = not_checked

        if health.database.status == "healthy" and health.dataset_provenance:
            dataset_id = health.dataset_provenance.dataset_id

            def check_forecasting() -> str:
                with session_factory() as session:
                    facility = session.scalars(
                        select(Facility)
                        .where(Facility.dataset_id == dataset_id)
                        .order_by(Facility.id)
                    ).first()
                    medicine = session.scalars(
                        select(Medicine)
                        .where(Medicine.dataset_id == dataset_id)
                        .order_by(Medicine.id)
                    ).first()
                    if facility is None or medicine is None:
                        raise RuntimeError(
                            "The dataset has no facility–medicine pair to forecast."
                        )
                    response = get_forecasts(
                        session,
                        dataset_id,
                        facility_id=facility.id,
                        medicine_id=medicine.id,
                        horizon=14,
                    )
                    if not response.forecasts:
                        raise RuntimeError(
                            "The forecasting probe returned no forecast record."
                        )
                    return "A live facility–medicine forecast was calculated."

            def check_optimizer() -> str:
                with session_factory() as session:
                    response = get_transfer_optimization(session, dataset_id)
                    if response.solver_status in {
                        "solver_failed",
                        "solver_failure",
                        "infeasible",
                    }:
                        raise RuntimeError(
                            f"Optimizer returned solver status {response.solver_status}: "
                            f"{response.solver_message}"
                        )
                    return (
                        f"Global optimizer executed; solver status "
                        f"{response.solver_status}."
                    )

            def check_crisis_lab() -> str:
                with session_factory() as session:
                    response = run_crisis_lab(
                        session,
                        dataset_id,
                        CrisisLabRunRequest(dataset_id=dataset_id),
                        persist=False,
                    )
                    if response.solver_status in {
                        "solver_failed",
                        "solver_failure",
                        "infeasible",
                    }:
                        raise RuntimeError(
                            f"CrisisLab solver status {response.solver_status}."
                        )
                    return (
                        "A current-source baseline CrisisLab result was returned "
                        "without writing a run record; "
                        f"solver status {response.solver_status}."
                    )

            def check_evaluation() -> str:
                with session_factory() as session:
                    rows = session.scalars(
                        select(DailyConsumption)
                        .where(DailyConsumption.dataset_id == dataset_id)
                        .order_by(
                            DailyConsumption.facility_id,
                            DailyConsumption.medicine_id,
                            DailyConsumption.consumption_date,
                        )
                    ).all()
                    histories: dict[tuple[str, str], list[int]] = {}
                    for row in rows:
                        key = (row.facility_id, row.medicine_id)
                        histories.setdefault(key, []).append(row.quantity_requested)
                    for key in sorted(histories):
                        result = evaluate_forecast_methods(histories[key])
                        if result is not None:
                            return (
                                "The evaluation forecast-metric pipeline completed "
                                f"for one series with {result.test_observations} test observations."
                            )
                    raise RuntimeError(
                        "No series has enough chronological history for an evaluation probe."
                    )

            forecasting_check = _timed_readiness_check(check_forecasting)
            optimizer_check = _timed_readiness_check(check_optimizer)
            crisis_check = _timed_readiness_check(check_crisis_lab)
            evaluation_check = _timed_readiness_check(check_evaluation)

        service_checks = (
            forecasting_check,
            optimizer_check,
            crisis_check,
            evaluation_check,
        )
        if health.database.status != "healthy" or health.dataset_provenance is None:
            overall_status = "unavailable"
        elif all(check.status == "healthy" for check in service_checks):
            overall_status = "ready"
        else:
            overall_status = "degraded"

        return SystemReadinessResponse(
            **health.model_dump(exclude={"overall_status"}),
            overall_status=overall_status,
            forecasting=forecasting_check,
            optimizer=optimizer_check,
            crisis_lab=crisis_check,
            evaluation=evaluation_check,
        )

    @app.post(
        "/api/v1/demo/restore-baseline",
        response_model=DemoBaselineRestoreResponse,
    )
    def restore_demo_baseline_endpoint(
        request: DemoBaselineRestoreRequest,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
    ) -> DemoBaselineRestoreResponse:
        restore_enabled, restore_detail = _demo_baseline_restoration_status(
            database_engine
        )
        if not restore_enabled:
            raise HTTPException(status_code=409, detail=restore_detail)

        config = GeneratorConfig()
        with session_factory() as session:
            existing = session.get(DatasetMetadata, config.dataset_id)
            if existing is not None:
                history_models = (
                    CrisisLabRun,
                    EvaluationRun,
                    TransferProposalRun,
                    TransferProposal,
                    TransferProposalAudit,
                )
                has_history = any(
                    session.scalar(
                        select(model.id)
                        .where(model.dataset_id == config.dataset_id)
                        .limit(1)
                    )
                    is not None
                    for model in history_models
                )
                if has_history:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "Baseline restoration was refused because this dataset "
                            "has proposal, CrisisLab, or evaluation history. Start a "
                            "fresh isolated medinexus-demo*.db file to preserve those records."
                        ),
                    )

        report = generate_dataset(database_engine, config)
        with session_factory() as session:
            metadata = session.get(DatasetMetadata, report.dataset_id)
            if metadata is None:
                raise RuntimeError(
                    "Dataset generation completed without persisted provenance."
                )
            provenance = DatasetProvenance(
                dataset_id=metadata.dataset_id,
                random_seed=metadata.random_seed,
                generator_version=metadata.generator_version,
                as_of_date=metadata.as_of_date,
                generated_at=metadata.generated_at,
                facility_count=metadata.facility_count,
                medicine_count=metadata.medicine_count,
                supplier_count=metadata.supplier_count,
                historical_days=metadata.historical_days,
                is_synthetic=metadata.is_synthetic,
            )
        return DemoBaselineRestoreResponse(
            dataset=provenance,
            validation_status=report.validation_status,
            inventory_batches_created=report.inventory_batches_created,
            consumption_observations_created=report.consumption_observations_created,
            routes_created=report.routes_created,
            purchase_orders_created=report.purchase_orders_created,
            restored_at=datetime.now(timezone.utc).isoformat(),
        )

    @app.get("/api/v1/forecasts", response_model=ForecastCollectionResponse)
    def forecasts_endpoint(
        facility_id: str | None = None,
        medicine_id: str | None = None,
        risk_level: RiskLevel | None = None,
        horizon: int = Query(default=14),
        dataset_id: str | None = None,
        as_of_date: date | None = None,
        session: Session = Depends(database_session),
    ) -> ForecastCollectionResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            return get_forecasts(
                session,
                selected_dataset,
                facility_id=facility_id,
                medicine_id=medicine_id,
                risk_level=risk_level,
                horizon=horizon,
                thresholds=risk_thresholds,
                as_of_date=as_of_date,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/stockout-risks",
        response_model=StockoutRiskCollectionResponse,
    )
    def stockout_risks_endpoint(
        facility_id: str | None = None,
        medicine_id: str | None = None,
        risk_level: RiskLevel | None = None,
        dataset_id: str | None = None,
        as_of_date: date | None = None,
        session: Session = Depends(database_session),
    ) -> StockoutRiskCollectionResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            return get_stockout_risks(
                session,
                selected_dataset,
                facility_id=facility_id,
                medicine_id=medicine_id,
                risk_level=risk_level,
                thresholds=risk_thresholds,
                as_of_date=as_of_date,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/stockout-risks/{facility_id}/{medicine_id}",
        response_model=StockoutRiskDetailResponse,
    )
    def stockout_risk_detail_endpoint(
        facility_id: str,
        medicine_id: str,
        dataset_id: str | None = None,
        as_of_date: date | None = None,
        session: Session = Depends(database_session),
    ) -> StockoutRiskDetailResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            return get_stockout_risk(
                session,
                selected_dataset,
                facility_id,
                medicine_id,
                thresholds=risk_thresholds,
                as_of_date=as_of_date,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    def resolved_forecasts(
        session: Session,
        dataset_id: str,
        facility_id: str | None,
        medicine_id: str | None,
        as_of_date: date | None = None,
    ):
        return get_forecasts(
            session,
            dataset_id,
            facility_id=facility_id,
            medicine_id=medicine_id,
            horizon=14,
            thresholds=risk_thresholds,
            as_of_date=as_of_date,
        ).forecasts

    @app.get(
        "/api/v1/inventory-positions",
        response_model=InventoryPositionCollectionResponse,
    )
    def inventory_positions_endpoint(
        facility_id: str | None = None,
        medicine_id: str | None = None,
        dataset_id: str | None = None,
        as_of_date: date | None = None,
        session: Session = Depends(database_session),
    ) -> InventoryPositionCollectionResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            forecasts = resolved_forecasts(
                session, selected_dataset, facility_id, medicine_id, as_of_date
            )
            return get_inventory_positions(
                session,
                selected_dataset,
                forecasts,
                facility_id=facility_id,
                medicine_id=medicine_id,
                as_of_date=as_of_date,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/expiry-intelligence",
        response_model=ExpiryIntelligenceResponse,
    )
    def expiry_intelligence_endpoint(
        facility_id: str | None = None,
        medicine_id: str | None = None,
        dataset_id: str | None = None,
        session: Session = Depends(database_session),
    ) -> ExpiryIntelligenceResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            forecasts = resolved_forecasts(
                session, selected_dataset, facility_id, medicine_id
            )
            return get_expiry_intelligence(
                session,
                selected_dataset,
                forecasts,
                facility_id=facility_id,
                medicine_id=medicine_id,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/transfers/eligibility",
        response_model=TransferEligibilityResponse,
    )
    def transfer_eligibility_endpoint(
        facility_id: str | None = None,
        medicine_id: str | None = None,
        dataset_id: str | None = None,
        session: Session = Depends(database_session),
    ) -> TransferEligibilityResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            forecasts = resolved_forecasts(
                session, selected_dataset, facility_id, medicine_id
            )
            positions = get_inventory_positions(
                session,
                selected_dataset,
                forecasts,
                facility_id=None,
                medicine_id=medicine_id,
            ).positions
            return get_transfer_eligibility(
                session,
                selected_dataset,
                positions,
                facility_id=facility_id,
                medicine_id=medicine_id,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/procurement/recommendations",
        response_model=ProcurementRecommendationsResponse,
    )
    def procurement_recommendations_endpoint(
        medicine_id: str | None = None,
        dataset_id: str | None = None,
        session: Session = Depends(database_session),
    ) -> ProcurementRecommendationsResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            forecasts = resolved_forecasts(
                session, selected_dataset, None, medicine_id
            )
            positions = get_inventory_positions(
                session,
                selected_dataset,
                forecasts,
                medicine_id=medicine_id,
            ).positions
            return get_procurement_recommendations(
                session,
                selected_dataset,
                positions,
                medicine_id=medicine_id,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post(
        "/api/v1/transfers/optimize",
        response_model=TransferOptimizationResponse,
    )
    def transfer_optimization_endpoint(
        request: TransferOptimizationRequest,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferOptimizationResponse:
        selected_dataset = resolve_dataset_id(
            session,
            request.dataset_id,
        )
        try:
            return get_transfer_optimization(
                session,
                selected_dataset,
                facility_id=request.facility_id,
                medicine_id=request.medicine_id,
                as_of_date=request.as_of_date,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/transfers/operator",
        response_model=TransferOperatorIdentityResponse,
    )
    def transfer_operator_endpoint(
        operator: LocalOperatorIdentity = Depends(require_local_operator),
    ) -> TransferOperatorIdentityResponse:
        return TransferOperatorIdentityResponse(
            operator_identifier=operator.operator_identifier,
            role=operator.role,
        )

    @app.post(
        "/api/v1/transfers/proposals/generate",
        response_model=TransferProposalGenerationResponse,
    )
    def generate_transfer_proposals_endpoint(
        request: TransferProposalGenerationRequest,
        operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferProposalGenerationResponse:
        selected_dataset = resolve_dataset_id(session, request.dataset_id)
        try:
            return generate_transfer_proposals(
                session,
                selected_dataset,
                operator.operator_identifier,
            )
        except TransferWorkflowConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/transfers/proposals",
        response_model=TransferProposalListResponse,
    )
    def transfer_proposals_endpoint(
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        dataset_id: str | None = None,
        status: TransferProposalStatus | None = None,
        session: Session = Depends(database_session),
    ) -> TransferProposalListResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            return list_transfer_proposals(session, selected_dataset, status)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/transfers/proposals/{proposal_id}",
        response_model=TransferProposalDetailResponse,
    )
    def transfer_proposal_detail_endpoint(
        proposal_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferProposalDetailResponse:
        try:
            return get_transfer_proposal(session, str(proposal_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post(
        "/api/v1/transfers/proposals/{proposal_id}/approve",
        response_model=TransferProposalDetailResponse,
    )
    def approve_transfer_proposal_endpoint(
        proposal_id: UUID,
        request: TransferProposalReviewRequest,
        operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferProposalDetailResponse:
        try:
            return review_transfer_proposal(
                session,
                str(proposal_id),
                request,
                TransferProposalStatus.APPROVED,
                operator.operator_identifier,
            )
        except TransferWorkflowConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post(
        "/api/v1/transfers/proposals/{proposal_id}/reject",
        response_model=TransferProposalDetailResponse,
    )
    def reject_transfer_proposal_endpoint(
        proposal_id: UUID,
        request: TransferProposalReviewRequest,
        operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferProposalDetailResponse:
        try:
            return review_transfer_proposal(
                session,
                str(proposal_id),
                request,
                TransferProposalStatus.REJECTED,
                operator.operator_identifier,
            )
        except TransferWorkflowConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/transfers/proposals/{proposal_id}/audit",
        response_model=TransferProposalAuditResponse,
    )
    def transfer_proposal_audit_endpoint(
        proposal_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> TransferProposalAuditResponse:
        try:
            return get_transfer_proposal_audit(session, str(proposal_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post(
        "/api/v1/crisis-lab/runs",
        response_model=CrisisLabRunResponse,
    )
    def crisis_lab_run_endpoint(
        request: CrisisLabRunRequest,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> CrisisLabRunResponse:
        selected_dataset = resolve_dataset_id(session, request.dataset_id)
        try:
            return run_crisis_lab(
                session,
                selected_dataset,
                request,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/crisis-lab/runs/{run_id}",
        response_model=CrisisLabRunResponse,
    )
    def crisis_lab_get_run_endpoint(
        run_id: str,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> CrisisLabRunResponse:
        if not is_synthetic_run(session, session.get(CrisisLabRun, run_id)):
            raise HTTPException(status_code=404, detail="Unknown CrisisLab run ID.")
        try:
            return get_crisis_lab_run(session, run_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.post(
        "/api/v1/decision-intelligence/ask",
        response_model=DecisionAssistantResponse,
    )
    def decision_intelligence_endpoint(
        request: DecisionQuestionRequest,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> DecisionAssistantResponse:
        selected_dataset = resolve_dataset_id(session, request.dataset_id)
        try:
            return answer_decision_question(
                session,
                request,
                selected_dataset,
            )
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.post(
        "/api/v1/evaluations/runs",
        response_model=EvaluationRunResponse,
    )
    def run_evaluation_endpoint(
        request: EvaluationRunRequest,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> EvaluationRunResponse:
        selected_dataset = resolve_dataset_id(session, request.dataset_id)
        try:
            return run_evaluation_suite(session, selected_dataset)
        except EvaluationConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs",
        response_model=EvaluationRunListResponse,
    )
    def evaluation_runs_endpoint(
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        dataset_id: str | None = None,
        limit: int = Query(default=50, ge=1, le=100),
        session: Session = Depends(database_session),
    ) -> EvaluationRunListResponse:
        selected_dataset = resolve_dataset_id(session, dataset_id)
        try:
            return list_evaluation_runs(session, selected_dataset, limit)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs/{run_id}",
        response_model=EvaluationRunResponse,
    )
    def evaluation_run_detail_endpoint(
        run_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> EvaluationRunResponse:
        if not is_synthetic_run(session, session.get(EvaluationRun, str(run_id))):
            raise HTTPException(status_code=404, detail="Unknown evaluation run ID.")
        try:
            return get_evaluation_run(session, str(run_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs/{run_id}/forecasting",
        response_model=ForecastingComparisonResponse,
    )
    def evaluation_forecasting_endpoint(
        run_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> ForecastingComparisonResponse:
        if not is_synthetic_run(session, session.get(EvaluationRun, str(run_id))):
            raise HTTPException(status_code=404, detail="Unknown evaluation run ID.")
        try:
            return get_forecasting_comparison(session, str(run_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs/{run_id}/optimization",
        response_model=OptimizationComparisonResponse,
    )
    def evaluation_optimization_endpoint(
        run_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> OptimizationComparisonResponse:
        if not is_synthetic_run(session, session.get(EvaluationRun, str(run_id))):
            raise HTTPException(status_code=404, detail="Unknown evaluation run ID.")
        try:
            return get_optimization_comparison(session, str(run_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs/{run_id}/ablation",
        response_model=AblationResultsResponse,
    )
    def evaluation_ablation_endpoint(
        run_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> AblationResultsResponse:
        if not is_synthetic_run(session, session.get(EvaluationRun, str(run_id))):
            raise HTTPException(status_code=404, detail="Unknown evaluation run ID.")
        try:
            return get_ablation_results(session, str(run_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get(
        "/api/v1/evaluations/runs/{run_id}/crisis",
        response_model=CrisisBenchmarkResponse,
    )
    def evaluation_crisis_endpoint(
        run_id: UUID,
        _operator: LocalOperatorIdentity = Depends(require_local_operator),
        session: Session = Depends(database_session),
    ) -> CrisisBenchmarkResponse:
        if not is_synthetic_run(session, session.get(EvaluationRun, str(run_id))):
            raise HTTPException(status_code=404, detail="Unknown evaluation run ID.")
        try:
            return get_crisis_benchmark(session, str(run_id))
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    return app
