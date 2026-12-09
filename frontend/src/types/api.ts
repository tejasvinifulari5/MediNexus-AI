export interface DatasetMetadata {
  dataset_id: string
  is_synthetic: boolean
  as_of_date: string
}

export type ReadinessStatus = 'healthy' | 'degraded' | 'unavailable' | 'not_checked'

export interface ServiceCheck {
  status: ReadinessStatus
  detail: string
  duration_ms: number | null
}

export interface DatasetProvenance {
  dataset_id: string
  random_seed: number
  generator_version: string
  as_of_date: string
  generated_at: string
  facility_count: number
  medicine_count: number
  supplier_count: number
  historical_days: number
  is_synthetic: boolean
}

export interface HealthResponse {
  checked_at: string
  overall_status: 'ready' | 'degraded' | 'unavailable'
  api: ServiceCheck
  database: ServiceCheck
  dataset: ServiceCheck
  dataset_provenance: DatasetProvenance | null
  demo_baseline_restore_enabled: boolean
  demo_baseline_restore_detail: string
}

export interface SystemReadinessResponse extends HealthResponse {
  forecasting: ServiceCheck
  optimizer: ServiceCheck
  crisis_lab: ServiceCheck
  evaluation: ServiceCheck
}

export interface DemoBaselineRestoreResponse {
  dataset: DatasetProvenance
  validation_status: string
  inventory_batches_created: number
  consumption_observations_created: number
  routes_created: number
  purchase_orders_created: number
  restored_at: string
}

export type RiskLevel =
  | 'critical'
  | 'high'
  | 'medium'
  | 'low'
  | 'insufficient_data'

export interface RiskRecord {
  facility_id: string
  medicine_id: string
  facility_name: string
  medicine_name: string
  quantity_unit: string
  forecast_method: string | null
  risk_level: RiskLevel
  data_sufficiency_status: 'sufficient' | 'insufficient'
  usable_stock: number
  average_predicted_daily_demand: number
  estimated_days_of_stock: number | null
  estimated_stockout_date: string | null
  predicted_demand_next_7_days: number | null
  predicted_demand_next_14_days: number | null
  expected_unmet_demand_over_forecast_horizon: number | null
  projected_risk_level_after_confirmed_inbound: RiskLevel
  projected_stockout_date_after_confirmed_inbound: string | null
  projected_unmet_demand_after_confirmed_inbound: number | null
  confirmed_inbound_quantity: number
  incoming_quantity_within_7_days: number
  incoming_quantity_within_14_days: number
  overdue_open_order_quantity: number
  recent_demand_safeguard_applied: boolean
  forecast_horizon_days: number
  risk_explanation: string
  contributing_factors: RiskFactors
  evaluation_metrics: ForecastMetrics | null
  limitations: string[]
}

export interface ForecastMetrics {
  mae: number
  rmse: number
  wape: number | null
  wape_defined: boolean
}

export interface RiskFactors {
  usable_inventory: number
  unexpired_on_hand_inventory: number
  reserved_inventory_excluded: number
  expired_inventory_excluded: number
  recent_consumption_trend: string
  recent_consumption_trend_change_percent: number | null
  average_predicted_daily_demand: number
  predicted_demand_next_7_days: number | null
  predicted_demand_next_14_days: number | null
  recent_demand_safeguard_applied: boolean
  historical_observations: number
}

export interface StockoutRiskResponse extends DatasetMetadata {
  risks: RiskRecord[]
}

export interface InboundOrder {
  order_id: string
  supplier_id: string
  supplier_name: string
  quantity: number
  expected_on: string
}

export interface InventoryPosition {
  facility_id: string
  facility_name: string
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  physical_on_hand_quantity: number
  reserved_quantity: number
  expired_quantity: number
  unexpired_usable_quantity: number
  confirmed_incoming_quantity: number
  incoming_quantity_within_7_days: number
  incoming_quantity_within_14_days: number
  overdue_open_order_quantity: number
  confirmed_inbound_orders: InboundOrder[]
  overdue_open_orders: InboundOrder[]
  average_recent_daily_demand: number
  forecast_demand_next_7_days: number | null
  forecast_demand_next_14_days: number | null
  safeguarded_demand_next_7_days: number | null
  safeguarded_demand_next_14_days: number | null
  recent_demand_safeguard_applied: boolean
  safety_stock: number
  projected_available_inventory_14_days: number | null
  is_synthetic: boolean
}

export interface InventoryPositionResponse extends DatasetMetadata {
  positions: InventoryPosition[]
}

export interface SupplierOption {
  supplier_id: string
  supplier_name: string
  lead_time_days: number
  minimum_order_quantity: number
  expected_delivery_date: string
  recommended: boolean
}

export interface ProcurementRecommendation {
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  current_usable_network_stock: number
  safety_stock: number
  forecast_network_demand_during_lead_time: number
  planning_lead_time_days: number
  confirmed_inbound_within_lead_time: number
  overdue_open_order_quantity: number
  estimated_procurement_gap: number
  suggested_order_quantity: number
  recommended_supplier_id: string | null
  recommended_supplier_name: string | null
  expected_delivery_date: string | null
  suitable_suppliers: SupplierOption[]
  explanation: string
}

export interface ProcurementRecommendationsResponse extends DatasetMetadata {
  recommendations: ProcurementRecommendation[]
}

export type ExpiryStatus =
  | 'expired'
  | 'within_7_days'
  | 'within_30_days'
  | 'within_60_days'
  | 'healthy'

export interface ExpiryBatch {
  batch_id: string
  batch_code: string
  facility_id: string
  facility_name: string
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  expires_on: string
  days_until_expiry: number
  status: ExpiryStatus
  quantity_on_hand: number
  quantity_reserved: number
  unreserved_quantity: number
  quantity_at_risk: number
  estimated_wastage_quantity: number
}

export interface ExpiryFacilitySummary {
  facility_id: string
  facility_name: string
  batch_count: number
  expired_batch_count: number
  expired_quantity: number
  at_risk_quantity_within_7_days: number
  at_risk_quantity_within_30_days: number
  at_risk_quantity_within_60_days: number
  estimated_wastage_within_7_days: number
  estimated_wastage_within_30_days: number
  estimated_wastage_within_60_days: number
  healthy_batch_count: number
}

export interface ExpiryMedicineSummary {
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  batch_count: number
  expired_batch_count: number
  expired_quantity: number
  at_risk_quantity_within_7_days: number
  at_risk_quantity_within_30_days: number
  at_risk_quantity_within_60_days: number
  estimated_wastage_within_7_days: number
  estimated_wastage_within_30_days: number
  estimated_wastage_within_60_days: number
  healthy_batch_count: number
}

export interface ExpiryIntelligenceResponse extends DatasetMetadata {
  batches: ExpiryBatch[]
  facility_summaries: ExpiryFacilitySummary[]
  medicine_summaries: ExpiryMedicineSummary[]
}

export interface TransferEdge {
  donor_facility_id: string
  donor_facility_name: string
  receiver_facility_id: string
  receiver_facility_name: string
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  eligible_donor_batch_ids: string[]
  maximum_transferable_quantity: number
  receiver_shortage: number
  donor_safety_stock: number
  donor_usable_stock: number
  route_id: string | null
  route_available: boolean
  route_travel_time_hours: number | null
  route_capacity: number | null
  estimated_arrival_date: string | null
  batch_expiry_eligible: boolean
  eligible: boolean
  rejection_reasons: string[]
}

export interface TransferEligibilityResponse extends DatasetMetadata {
  eligible_edge_count: number
  rejected_edge_count: number
  rejection_counts: Record<string, number>
  edges: TransferEdge[]
}

export interface TransferOptimizationResponse extends DatasetMetadata {
  solver_status: string
  network_metrics: {
    network_service_level: number
  }
}

export interface CrisisLabDemandSurge {
  medicine_id: string
  percentage: number
}

export interface CrisisLabSupplierDelay {
  purchase_order_id: string
  delay_days: number
}

export interface CrisisLabRunRequest {
  dataset_id?: string | null
  demand_surges?: CrisisLabDemandSurge[]
  supplier_delays?: CrisisLabSupplierDelay[]
  route_outages?: Array<{ route_id: string }>
  facility_outages?: Array<{ facility_id: string }>
  batch_expiries?: Array<{ batch_id: string }>
}

export interface CrisisLabSituation {
  description: string
  projected_unmet_demand_by_medicine: Record<string, number>
  network_service_level: number
  quantity_transferred: number
  transportation_cost: number
  facilities_protected_from_projected_stockouts: number
  expiry_risk_quantity_rescued: number
  eligible_transfers: number
  selected_transfers: number
}

export interface CrisisLabTransfer {
  donor_facility_id: string
  receiver_facility_id: string
  medicine_id: string
  quantity_unit: string
  source_batch_id: string
  allocated_quantity: number
  expected_arrival_date: string
  route_id: string
  transportation_cost: number
}

export interface CrisisLabStrategyResult extends CrisisLabSituation {
  strategy: string
  medicine_shortage_breakdown: Record<string, number>
  selected_transfer_details: CrisisLabTransfer[]
  solver_status: string
  solver_message: string
  explanation: string
}

export interface CrisisLabDifference {
  strategy: string
  unmet_demand_absolute_change_from_disrupted: number
  unmet_demand_percentage_change_from_disrupted: number | null
  unmet_demand_absolute_change_from_baseline: number
  unmet_demand_percentage_change_from_baseline: number | null
  network_service_level_absolute_change_from_disrupted: number
}

export interface CrisisLabRunResponse {
  run_id: string
  dataset_id: string
  is_synthetic: boolean
  as_of_date: string
  simulation_timestamp: string
  baseline_situation: CrisisLabSituation
  disrupted_situation: CrisisLabSituation
  strategy_results: CrisisLabStrategyResult[]
  differences: CrisisLabDifference[]
  affected_facilities_and_medicines: string[]
  solver_status: string
  assumptions: string[]
  limitations: string[]
}

export type TransferProposalStatus =
  | 'pending_review'
  | 'approved'
  | 'rejected'
  | 'stale'
  | 'superseded'

export interface OptimizationTransfer {
  donor_facility_id: string
  donor_facility_name: string
  receiver_facility_id: string
  receiver_facility_name: string
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  source_batch_id: string
  source_batch_code: string
  allocated_quantity: number
  expected_arrival_date: string
  receiver_shortage_addressed: number
  donor_stock_remaining: number
  donor_safety_stock_retained: number
  route_id: string
  travel_time_hours: number
  transportation_cost: number
  explanation: string
}

export interface TransferOptimizerStrategyResult {
  strategy: string
  projected_unmet_demand_by_medicine: Record<string, number>
  network_service_level: number
  transportation_cost: number
  quantity_transferred: number
  quantity_transferred_by_medicine: Record<string, number>
  facilities_protected_from_projected_stockouts: number
  expiry_risk_quantity_rescued: number
  selected_transfers: OptimizationTransfer[]
  explanation: string
}

export interface TransferOptimizerResponse {
  dataset_id: string
  is_synthetic: boolean
  as_of_date: string
  solver_status: string
  solver_message: string
  objective_value: number | null
  selected_transfers: OptimizationTransfer[]
  unselected_candidate_explanations: Array<{
    donor_facility_id: string
    receiver_facility_id: string
    medicine_id: string
    source_batch_id: string
    route_id: string
    reason: string
  }>
  baseline_comparison: TransferOptimizerStrategyResult[]
  network_metrics: {
    projected_unmet_demand_by_medicine: Record<string, number>
    network_service_level: number
    quantity_transferred_by_medicine: Record<string, number>
    transportation_cost: number
    facilities_protected_from_projected_stockouts: number
    expiry_risk_quantity_rescued: number
  }
  assumptions: string[]
  limitations: string[]
}

export interface TransferProposalRecord {
  proposal_id: string
  dataset_id: string
  optimizer_run_id: string
  source_snapshot_hash: string
  status: TransferProposalStatus
  recommendation: OptimizationTransfer
  batch_expiry_date: string
  generated_by: string
  generated_at: string
}

export interface TransferProposalRunRecord {
  optimizer_run_id: string
  dataset_id: string
  source_snapshot_hash: string
  optimizer_result_hash: string
  solver_status: string
  is_synthetic: boolean
  generated_by: string
  generated_at: string
  optimizer_response: TransferOptimizerResponse
}

export interface TransferProposalListResponse {
  dataset_id: string
  is_synthetic: boolean
  proposals: TransferProposalRecord[]
}

export interface TransferProposalGenerationRequest {
  dataset_id?: string | null
}

export interface TransferOperatorIdentityResponse {
  operator_identifier: 'operator-01' | 'supervisor-01'
  role: 'reviewer' | 'supervisor'
}

export interface TransferProposalGenerationResponse {
  dataset_id: string
  is_synthetic: boolean
  optimizer_run: TransferProposalRunRecord
  proposals: TransferProposalRecord[]
  already_generated: boolean
}

export interface TransferProposalDetailResponse {
  proposal: TransferProposalRecord
  optimizer_run: TransferProposalRunRecord
}

export interface TransferProposalReviewRequest {
  reason: string
}

export interface TransferProposalAuditRecord {
  audit_id: string
  dataset_id: string
  proposal_id: string
  optimizer_run_id: string
  previous_status: TransferProposalStatus | null
  new_status: TransferProposalStatus
  operator_identifier: string
  recorded_at: string
  reason: string
}

export interface TransferProposalAuditResponse {
  proposal_id: string
  dataset_id: string
  history: TransferProposalAuditRecord[]
}

export interface ApiErrorShape {
  status: number
  message: string
  details?: unknown
}

export type DecisionToolName =
  | 'get_inventory'
  | 'get_stockout_risks'
  | 'get_expiry_alerts'
  | 'get_procurement_recommendations'
  | 'find_eligible_transfers'
  | 'run_global_optimizer'
  | 'run_crisis_simulation'

export interface DecisionQuestionRequest {
  question: string
  dataset_id?: string | null
}

export interface DecisionToolExecution {
  tool_name: DecisionToolName
  status: 'succeeded' | 'failed'
  summary: string
  result: Record<string, unknown> | null
  error: string | null
}

export interface DecisionEvidence {
  evidence_id: string
  tool_name: DecisionToolName
  title: string
  source_ref: string
  details: Record<string, unknown>
}

export interface DecisionAction {
  description: string
  evidence_refs: string[]
  human_review_required: boolean
}

export interface DecisionImpact {
  source_tool: DecisionToolName
  comparison: string
  metric: string
  baseline_value: number
  evaluated_value: number
  change: number
  unit: string
  change_unit: string
  evidence_refs: string[]
}

export interface DecisionAssistantResponse extends DatasetMetadata {
  response_mode: 'deterministic_fallback'
  answer_status:
    | 'answered'
    | 'partial'
    | 'insufficient_evidence'
    | 'unsupported_question'
  situation_summary: string
  evidence: DecisionEvidence[]
  recommended_actions: DecisionAction[]
  expected_impact: DecisionImpact[]
  limitations: string[]
  tools_used: DecisionToolExecution[]
}

export interface EvaluationMetric {
  mae: number
  rmse: number
  wape: number | null
  wape_defined: boolean
}

export interface ForecastMethodResult {
  forecast_method: string
  metrics: EvaluationMetric
  evaluated_series_count: number
  test_observations: number
}

export interface ForecastGroupComparison {
  group_id: string
  group_name: string
  quantity_unit: string
  evaluated_series_count: number
  insufficient_data_series_count: number
  methods: ForecastMethodResult[]
  best_by_test_mae: string | null
}

export interface RollingOriginMethodResult {
  forecast_method: string
  metrics: EvaluationMetric | null
  mae_difference_vs_sma7: number | null
  rmse_difference_vs_sma7: number | null
  evaluated_series_count: number
  test_observations: number
}

export interface RollingOriginUnitComparison {
  quantity_unit: string
  evaluated_series_count: number
  insufficient_data_series_count: number
  origins_per_series: number
  methods: RollingOriginMethodResult[]
}

export interface RollingOriginBenchmark {
  history_start_date: string
  history_end_date: string
  history_observations: number
  horizon_days: number
  step_days: number
  minimum_training_observations: number
  minimum_origins_per_series: number
  evaluated_series_count: number
  insufficient_data_series_count: number
  insufficient_data_reasons: Record<string, number>
  aggregation_method: string
  by_quantity_unit: RollingOriginUnitComparison[]
}

export interface ForecastSeriesResult {
  facility_id: string
  facility_name: string
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  historical_observations: number
  data_status: 'evaluated' | 'insufficient_data'
  insufficient_reason: string | null
  train_observations: number
  validation_train_observations: number
  validation_observations: number
  test_observations: number
  validation_start_date: string | null
  validation_end_date: string | null
  test_start_date: string | null
  test_end_date: string | null
  methods: ForecastMethodResult[]
}

export interface ForecastingBenchmark {
  evaluated_series_count: number
  insufficient_data_series_count: number
  insufficient_data_reasons: Record<string, number>
  evaluation_horizon_days: number
  validation_horizon_days: number
  minimum_training_observations: number
  moving_average_window_days: number
  by_quantity_unit: ForecastGroupComparison[]
  by_medicine: ForecastGroupComparison[]
  by_facility_and_unit: ForecastGroupComparison[]
  series: ForecastSeriesResult[]
  rolling_origin: RollingOriginBenchmark | null
}

export interface MedicineStrategyMetrics {
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  unmet_demand_by_strategy: Record<string, number>
  quantity_transferred_by_strategy: Record<string, number>
  expiry_rescue_quantity_by_strategy: Record<string, number>
  unmet_demand_improvement_vs_greedy_percent: Record<string, number | null>
}

export interface OptimizationStrategyMetrics {
  strategy: string
  solver_status: string
  network_service_level: number
  transportation_cost: number
  facilities_protected: number
  explanation: string
}

export interface OptimizationBenchmark {
  solver_status: string
  solver_message: string
  runtime_ms: number
  same_initial_snapshot: boolean
  strategies: OptimizationStrategyMetrics[]
  by_medicine: MedicineStrategyMetrics[]
  expiry_wastage_assessment: string
  assumptions: string[]
  limitations: string[]
}

export interface AblationMedicineMetric {
  medicine_id: string
  medicine_name: string
  quantity_unit: string
  unmet_demand: number
  transportation_cost: number
  expiry_rescue_quantity: number
}

export interface AblationExperiment {
  experiment_id: string
  label: string
  status: 'measured' | 'unsupported'
  is_counterfactual: boolean
  constraints_enabled: string[]
  constraints_disabled: string[]
  solver_status: string | null
  by_medicine: AblationMedicineMetric[]
  explanation: string
}

export interface AblationStudy {
  experiments: AblationExperiment[]
  limitations: string[]
}

export interface CrisisStrategyMetrics {
  strategy: string
  solver_status: string
  network_service_level: number
  transportation_cost: number
  facilities_protected: number
  unmet_demand_by_medicine: Record<string, number>
  quantity_transferred_by_medicine: Record<string, number>
  quantity_units_by_medicine: Record<string, string>
  explanation: string
}

export interface CrisisScenarioBenchmark {
  scenario_id: string
  label: string
  status: 'completed' | 'skipped' | 'failed'
  configuration: Record<string, unknown>
  crisis_lab_run_id: string | null
  baseline_service_level: number | null
  disrupted_service_level: number | null
  strategies: CrisisStrategyMetrics[]
  solver_status: string | null
  error: string | null
  limitations: string[]
}

export interface CrisisBenchmark {
  scenarios: CrisisScenarioBenchmark[]
  limitations: string[]
}

export interface EvaluationConfiguration {
  algorithm_identifier: string
  forecasting_methods: string[]
  forecasting_evaluation_horizon_days: number
  forecasting_validation_horizon_days: number
  forecasting_minimum_training_observations: number
  forecasting_moving_average_window_days: number
  forecasting_rolling_origin_horizon_days: number
  forecasting_rolling_origin_step_days: number
  forecasting_rolling_origin_minimum_origins: number
  redistribution_strategies: string[]
  crisis_scenarios: Record<string, Record<string, unknown> | null>
  ablation_mode: string
  deterministic_inputs: boolean
}

export interface EvaluationRunSummary {
  run_id: string
  dataset_id: string
  dataset_seed: number
  generator_version: string
  as_of_date: string
  source_snapshot_hash: string
  executed_at: string
  is_synthetic: boolean
  forecasting_evaluated_series: number
  forecasting_insufficient_series: number
  optimizer_solver_status: string
  crisis_scenario_count: number
}

export interface EvaluationRunListResponse {
  dataset_id: string
  is_synthetic: boolean
  runs: EvaluationRunSummary[]
}

export interface EvaluationRunResponse extends EvaluationRunSummary {
  configuration: EvaluationConfiguration
  forecasting: ForecastingBenchmark
  optimization: OptimizationBenchmark
  ablation: AblationStudy
  crisis: CrisisBenchmark
}
