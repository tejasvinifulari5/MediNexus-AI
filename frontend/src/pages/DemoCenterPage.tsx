import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useOutletContext } from 'react-router-dom'
import {
  ArrowRight,
  CheckCircle2,
  ClipboardCheck,
  FlaskConical,
  PackageSearch,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Truck,
  Warehouse,
} from 'lucide-react'
import { ErrorState, EmptyState } from '../components/States'
import { LoadingState } from '../components/States'
import type { ApiLayoutContext } from '../components/AppLayout'
import { runForCurrentSession, type AuthRouteScope, type AuthSessionSnapshot } from '../lib/authSession'
import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { StatCard } from '../components/StatCard'
import { getEvaluationRuns, getExpiryIntelligence, getStockoutRisks, getSystemReadiness, getTransferEligibility, getTransferProposals, getInventoryPositions, restoreDemoBaseline, runTransferOptimization } from '../lib/api'
import type {
  EvaluationRunListResponse,
  ExpiryIntelligenceResponse,
  InventoryPositionResponse,
  ServiceCheck,
  StockoutRiskResponse,
  SystemReadinessResponse,
  TransferEligibilityResponse,
  TransferOptimizerResponse,
  TransferProposalListResponse,
} from '../types/api'

interface EvidenceResult<T> {
  data: T | null
  error: string | null
}

interface DemoEvidence {
  risks: EvidenceResult<StockoutRiskResponse>
  inventory: EvidenceResult<InventoryPositionResponse>
  expiry: EvidenceResult<ExpiryIntelligenceResponse>
  eligibility: EvidenceResult<TransferEligibilityResponse>
  proposals: EvidenceResult<TransferProposalListResponse>
  evaluations: EvidenceResult<EvaluationRunListResponse>
}

interface DemoStep {
  number: string
  title: string
  problem: string
  evidence: string
  href: string
  next: string
  action?: ReactNode
}

const RESTORE_CONFIRMATION = 'RESTORE SYNTHETIC DEMO BASELINE'

function messageOf(error: unknown): string {
  if (typeof error === 'object' && error !== null && 'message' in error) {
    return String(error.message)
  }
  return 'The request could not be completed.'
}

function evidenceResult<T>(result: PromiseSettledResult<T>): EvidenceResult<T> {
  return result.status === 'fulfilled'
    ? { data: result.value, error: null }
    : { data: null, error: messageOf(result.reason) }
}

function readinessClasses(status: ServiceCheck['status']): string {
  if (status === 'healthy') return 'border-emerald-200 bg-emerald-50 text-emerald-800'
  if (status === 'degraded') return 'border-amber-200 bg-amber-50 text-amber-800'
  if (status === 'unavailable') return 'border-rose-200 bg-rose-50 text-rose-800'
  return 'border-slate-200 bg-slate-50 text-slate-600'
}

function statusLabel(status: ServiceCheck['status']): string {
  return status.replaceAll('_', ' ')
}

function ReadinessCard({ label, check }: { label: string; check: ServiceCheck }) {
  return (
    <article className="rounded-md border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-[#102b3a]">{label}</h3>
        <span className={`rounded-full border px-2 py-1 text-[11px] font-semibold capitalize ${readinessClasses(check.status)}`}>
          {statusLabel(check.status)}
        </span>
      </div>
      <p className="mt-2 break-words text-xs leading-5 text-slate-600">{check.detail}</p>
      {check.duration_ms !== null && (
        <p className="mt-2 text-[10px] tabular-nums text-slate-400">Probe {check.duration_ms.toFixed(2)} ms</p>
      )}
    </article>
  )
}

function DemoStepCard({ step }: { step: DemoStep }) {
  return (
    <article className="grid gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-[40px_minmax(0,1fr)] sm:p-5">
      <div className="flex h-9 w-9 items-center justify-center rounded-full bg-[#edf7f5] text-xs font-bold tabular-nums text-[#176a66]">
        {step.number}
      </div>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-sm font-semibold text-[#102b3a]">{step.title}</h3>
          {step.action}
        </div>
        <dl className="mt-3 grid gap-3 text-xs leading-5 sm:grid-cols-2">
          <div>
            <dt className="font-semibold text-slate-500">Problem</dt>
            <dd className="mt-0.5 text-slate-700">{step.problem}</dd>
          </div>
          <div>
            <dt className="font-semibold text-slate-500">Evidence</dt>
            <dd className="mt-0.5 break-words text-slate-700">{step.evidence}</dd>
          </div>
        </dl>
        <Link
          to={step.href}
          className="mt-3 inline-flex min-h-9 items-center gap-1.5 rounded-md border border-slate-200 px-3 py-2 text-xs font-semibold text-[#176a66] hover:border-teal-300 hover:bg-teal-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700"
        >
          {step.next} <ArrowRight size={14} />
        </Link>
      </div>
    </article>
  )
}

export function DemoCenterPage() {
  const {
    datasetId,
    refreshStatus,
    operatorToken,
    operatorIdentity,
    authSessionGeneration,
    createAuthRouteScope,
  } = useOutletContext<ApiLayoutContext>()
  const [readiness, setReadiness] = useState<SystemReadinessResponse | null>(null)
  const [readinessError, setReadinessError] = useState<string | null>(null)
  const [frontendApiCheck, setFrontendApiCheck] = useState<ServiceCheck>({
    status: 'not_checked',
    detail: 'The browser has not checked API connectivity yet.',
    duration_ms: null,
  })
  const [loadingReadiness, setLoadingReadiness] = useState(false)
  const [evidence, setEvidence] = useState<DemoEvidence | null>(null)
  const [loadingEvidence, setLoadingEvidence] = useState(false)
  const [optimizerResult, setOptimizerResult] = useState<TransferOptimizerResponse | null>(null)
  const [optimizerError, setOptimizerError] = useState<string | null>(null)
  const [runningOptimizer, setRunningOptimizer] = useState(false)
  const [restoreText, setRestoreText] = useState('')
  const [restoring, setRestoring] = useState(false)
  const [restoreError, setRestoreError] = useState<string | null>(null)
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null)
  const initialReadinessStarted = useRef(false)
  const evidenceDatasetRequested = useRef<string | null>(null)
  const routeScopeRef = useRef<AuthRouteScope | null>(null)

  useEffect(() => {
    const routeScope = createAuthRouteScope()
    routeScopeRef.current = routeScope
    return () => {
      routeScope.dispose()
      if (routeScopeRef.current === routeScope) routeScopeRef.current = null
      initialReadinessStarted.current = false
      evidenceDatasetRequested.current = null
    }
  }, [createAuthRouteScope])

  const loadReadiness = useCallback(async (session: AuthSessionSnapshot) => {
    if (!session.isCurrent()) return
    setLoadingReadiness(true)
    setReadinessError(null)
    setFrontendApiCheck({
      status: 'not_checked',
      detail: 'Checking the browser-to-API request.',
      duration_ms: null,
    })
    try {
      const result = await runForCurrentSession(session, () => getSystemReadiness())
      if (result === undefined || !session.isCurrent()) return
      setReadiness(result)
      setFrontendApiCheck({
        status: 'healthy',
        detail: 'The browser received the typed readiness response.',
        duration_ms: null,
      })
    } catch (error) {
      if (!session.isCurrent()) return
      const message = messageOf(error)
      setReadiness(null)
      setReadinessError(message)
      setFrontendApiCheck({
        status: 'unavailable',
        detail: message,
        duration_ms: null,
      })
    } finally {
      if (session.isCurrent()) setLoadingReadiness(false)
    }
  }, [])

  const loadEvidence = useCallback(async (
    selectedDataset: string,
    session: AuthSessionSnapshot,
    token: string,
    hasVerifiedIdentity: boolean,
  ) => {
    if (!session.isCurrent()) return
    setLoadingEvidence(true)
    const proposalRequest = hasVerifiedIdentity && token.trim()
      ? runForCurrentSession(
        session,
        () => getTransferProposals(selectedDataset, token),
      ).then((response) => {
        if (response === undefined) {
          throw new Error('The operator session is no longer current.')
        }
        return response
      })
      : Promise.reject(new Error('Verify a local operator token to load proposal evidence.'))
    const results = await Promise.allSettled([
      getStockoutRisks(selectedDataset),
      getInventoryPositions(selectedDataset),
      getExpiryIntelligence(selectedDataset),
      getTransferEligibility(selectedDataset),
      proposalRequest,
      hasVerifiedIdentity && token.trim()
        ? runForCurrentSession(
          session,
          () => getEvaluationRuns(selectedDataset, token),
        ).then((response) => {
          if (response === undefined) {
            throw new Error('The operator session is no longer current.')
          }
          return response
        })
        : Promise.reject(new Error('Verify a local operator token to load evaluation history.')),
    ])
    if (!session.isCurrent()) return
    setEvidence({
      risks: evidenceResult(results[0]),
      inventory: evidenceResult(results[1]),
      expiry: evidenceResult(results[2]),
      eligibility: evidenceResult(results[3]),
      proposals: evidenceResult(results[4]),
      evaluations: evidenceResult(results[5]),
    })
    if (session.isCurrent()) setLoadingEvidence(false)
  }, [])

  useEffect(() => {
    if (initialReadinessStarted.current) return
    const session = routeScopeRef.current?.capture()
    if (!session) return
    initialReadinessStarted.current = true
    void loadReadiness(session)
  }, [authSessionGeneration, loadReadiness])

  useEffect(() => {
    if (datasetId) {
      const requestKey = `${datasetId}:${authSessionGeneration}`
      if (evidenceDatasetRequested.current === requestKey) return
      evidenceDatasetRequested.current = requestKey
      const session = routeScopeRef.current?.capture()
      if (session) {
        void loadEvidence(
          datasetId,
          session,
          operatorToken,
          operatorIdentity !== null,
        )
      }
    } else {
      evidenceDatasetRequested.current = null
      setEvidence(null)
    }
  }, [
    authSessionGeneration,
    datasetId,
    loadEvidence,
    operatorIdentity,
    operatorToken,
  ])

  const refreshPage = async () => {
    const session = routeScopeRef.current?.capture()
    if (!session?.isCurrent()) return
    await refreshStatus()
    if (!session.isCurrent()) return
    await loadReadiness(session)
    if (!session.isCurrent()) return
    if (datasetId) {
      await loadEvidence(
        datasetId,
        session,
        operatorToken,
        operatorIdentity !== null,
      )
    }
  }

  const runOptimizer = async () => {
    const session = routeScopeRef.current?.capture()
    if (!datasetId || !session?.isCurrent()) return
    setRunningOptimizer(true)
    setOptimizerError(null)
    try {
      const result = await runForCurrentSession(
        session,
        () => {
          if (!operatorToken.trim()) {
            throw new Error('Verify a local operator token before running optimization.')
          }
          return runTransferOptimization(datasetId, operatorToken)
        },
      )
      if (result !== undefined && session.isCurrent()) setOptimizerResult(result)
    } catch (error) {
      if (session.isCurrent()) setOptimizerError(messageOf(error))
    } finally {
      if (session.isCurrent()) setRunningOptimizer(false)
    }
  }

  const restoreBaseline = async () => {
    const session = routeScopeRef.current?.capture()
    if (!session?.isCurrent()) return
    if (!operatorIdentity || !operatorToken.trim()) {
      setRestoreError('Verify a local operator token on Transfer Approvals before restoring the demo baseline.')
      return
    }
    setRestoring(true)
    setRestoreError(null)
    setRestoreNotice(null)
    try {
      const response = await runForCurrentSession(
        session,
        () => restoreDemoBaseline(operatorToken),
      )
      if (response === undefined || !session.isCurrent()) return
      setRestoreNotice(
        `Baseline restored: ${response.dataset.dataset_id} · seed ${response.dataset.random_seed} · ${response.dataset.generator_version} · as of ${response.dataset.as_of_date}. Validation: ${response.validation_status}.`,
      )
      setRestoreText('')
      await refreshStatus()
      if (!session.isCurrent()) return
      await loadReadiness(session)
      if (!session.isCurrent()) return
      await loadEvidence(
        response.dataset.dataset_id,
        session,
        operatorToken,
        true,
      )
    } catch (error) {
      if (session.isCurrent()) setRestoreError(messageOf(error))
    } finally {
      if (session.isCurrent()) setRestoring(false)
    }
  }

  const stockoutCount = useMemo(() => {
    const risks = evidence?.risks.data?.risks
    return risks?.filter((risk) => risk.risk_level === 'critical' || risk.risk_level === 'high').length
  }, [evidence])
  const expiryCount = useMemo(
    () => evidence?.expiry.data?.batches.filter((batch) => batch.days_until_expiry <= 30).length,
    [evidence],
  )
  const inventoryCount = evidence?.inventory.data?.positions.length
  const eligibleCount = evidence?.eligibility.data?.eligible_edge_count
  const proposalCounts = useMemo(() => {
    const proposals = evidence?.proposals.data?.proposals
    return proposals ? {
      total: proposals.length,
      pending: proposals.filter((proposal) => proposal.status === 'pending_review').length,
      approved: proposals.filter((proposal) => proposal.status === 'approved').length,
      rejected: proposals.filter((proposal) => proposal.status === 'rejected').length,
    } : null
  }, [evidence])
  const savedEvaluationCount = evidence?.evaluations.data?.runs.length
  const latestEvaluation = evidence?.evaluations.data?.runs[0]?.run_id

  const evidenceText = (value: string | number | undefined, failure: string | null | undefined, loadingText: string): string => {
    if (loadingEvidence && value === undefined) return loadingText
    if (failure) return `Evidence unavailable: ${failure}`
    return value === undefined ? 'No value returned by the connected API.' : String(value)
  }

  const steps: DemoStep[] = [
    {
      number: '01',
      title: 'Healthcare network overview',
      problem: 'Start with the size and current provenance of the synthetic network.',
      evidence: readiness?.dataset_provenance
        ? `${readiness.dataset_provenance.facility_count} facilities · ${readiness.dataset_provenance.medicine_count} medicines · seed ${readiness.dataset_provenance.random_seed} · ${readiness.dataset_provenance.generator_version} · as of ${readiness.dataset_provenance.as_of_date}`
        : 'Dataset provenance appears here when the database contains a generated dataset.',
      href: '/',
      next: 'Open network overview',
    },
    {
      number: '02',
      title: 'Identify stockout risk',
      problem: 'Find facility–medicine pairs where projected demand may exceed usable supply.',
      evidence: `${evidenceText(stockoutCount, evidence?.risks.error ?? null, 'Loading stockout evidence')} critical or high risk records from the current risk API.`,
      href: '/stockouts',
      next: 'Inspect stockout risks',
    },
    {
      number: '03',
      title: 'Inspect stock and expiry',
      problem: 'Separate usable, reserved, expired and incoming quantities before acting.',
      evidence: `${evidenceText(inventoryCount, evidence?.inventory.error ?? null, 'Loading inventory evidence')} inventory positions; ${evidenceText(expiryCount, evidence?.expiry.error ?? null, 'Loading expiry evidence')} batches expired or due within 30 days.`,
      href: '/inventory',
      next: 'Inspect inventory',
    },
    {
      number: '04',
      title: 'Find stock rescue opportunities',
      problem: 'Check donor surplus, receiver shortage, route feasibility and batch validity.',
      evidence: evidenceText(eligibleCount, evidence?.eligibility.error ?? null, 'Loading transfer evidence') + ' eligible edges returned by the transfer eligibility service.',
      href: '/transfers',
      next: 'Review transfer candidates',
    },
    {
      number: '05',
      title: 'Run global optimization',
      problem: 'Compare constrained allocation with the no-transfer and greedy baselines.',
      evidence: optimizerResult
        ? `Solver ${optimizerResult.solver_status}; service level ${(optimizerResult.network_metrics.network_service_level * 100).toFixed(2)}%; ${optimizerResult.selected_transfers.length} optimizer-selected transfers.`
        : 'Run the actual optimizer below; no result is preloaded or fabricated.',
      href: '/transfers',
      next: 'Open Stock Rescue',
      action: (
        <button
          type="button"
          onClick={() => void runOptimizer()}
          disabled={!datasetId || runningOptimizer}
          className="inline-flex min-h-9 items-center gap-2 rounded-md bg-[#176a66] px-3 py-2 text-xs font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
        >
          {runningOptimizer ? 'Optimizing…' : 'Run optimizer'}
        </button>
      ),
    },
    {
      number: '06',
      title: 'Generate transfer proposals',
      problem: 'Turn only optimizer-selected transfers into proposals for operator review.',
      evidence: proposalCounts
        ? `${proposalCounts.total} saved proposals; ${proposalCounts.pending} pending review.`
        : evidenceText(undefined, evidence?.proposals.error ?? null, 'Loading proposal history'),
      href: '/transfer-approvals',
      next: 'Generate or inspect proposals',
    },
    {
      number: '07',
      title: 'Review and decide',
      problem: 'Inspect saved evidence, record a reasoned decision, and retain an audit trail.',
      evidence: proposalCounts
        ? `${proposalCounts.approved} approved records and ${proposalCounts.rejected} rejected records. Local bearer tokens map identities server-side; this is not enterprise SSO.`
        : 'The approval queue shows real saved proposals and audit history when present.',
      href: '/transfer-approvals',
      next: 'Open review queue',
    },
    {
      number: '08',
      title: 'Simulate a supply-chain crisis',
      problem: 'Apply a disruption to a snapshot to see how projected supply responds.',
      evidence: 'CrisisLab selects medicine, route, facility or batch identifiers from the current dataset.',
      href: '/crisis-lab',
      next: 'Configure a scenario',
    },
    {
      number: '09',
      title: 'Compare redistribution strategies',
      problem: 'Compare service level and modeled cost across Do Nothing, Greedy and Global MILP.',
      evidence: 'Strategy results and solver status are returned by the selected CrisisLab run.',
      href: '/crisis-lab',
      next: 'Compare strategies',
    },
    {
      number: '10',
      title: 'Inspect evaluation evidence',
      problem: 'Review chronological forecasting tests, optimization benchmarks and crisis results.',
      evidence: savedEvaluationCount === undefined
        ? evidenceText(undefined, evidence?.evaluations.error ?? null, 'Loading evaluation history')
        : `${savedEvaluationCount} saved evaluation run(s)${latestEvaluation ? `; latest ${latestEvaluation}` : ''}.`,
      href: '/evaluation-lab',
      next: 'Open Evaluation Lab',
    },
  ]

  const readinessChecks = readiness
    ? [
        ['Backend API', readiness.api],
        ['Database', readiness.database],
        ['Dataset', readiness.dataset],
        ['Forecasting', readiness.forecasting],
        ['Global optimizer', readiness.optimizer],
        ['CrisisLab', readiness.crisis_lab],
        ['Evaluation service', readiness.evaluation],
      ] as const
    : []

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Demo Center"
        description="A guided, evidence-linked walkthrough of MediNexus AI using the connected synthetic dataset and existing services."
        actions={(
          <button
            type="button"
            onClick={() => void refreshPage()}
            disabled={loadingReadiness || loadingEvidence}
            className="inline-flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw size={14} className={loadingReadiness || loadingEvidence ? 'animate-spin' : ''} />
            Refresh demo checks
          </button>
        )}
      />

      <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
        All displayed data is synthetic. This prototype is not clinically validated and does not execute physical medicine transfers, create purchase orders, or change operational inventory.
      </div>

      <SectionCard
        title="System readiness"
        description="Statuses reflect live requests or service probes. The readiness check runs real, non-persisting forecasting, optimizer, CrisisLab and evaluation probes against the selected dataset."
        actions={readiness && (
          <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold capitalize text-slate-700">
            Overall: {readiness.overall_status}
          </span>
        )}
      >
        {loadingReadiness && !readiness && <LoadingState label="Running live readiness probes..." />}
        {readinessError && (
          <div className="space-y-3">
            <ErrorState title="System readiness could not be checked" message={readinessError} />
            <button
              type="button"
              onClick={() => {
                const session = routeScopeRef.current?.capture()
                if (session) void loadReadiness(session)
              }}
              className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white"
            >
              Retry readiness check
            </button>
          </div>
        )}
        {readiness && (
          <>
            <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <ReadinessCard label="Frontend API connectivity" check={frontendApiCheck} />
              {readinessChecks.map(([label, check]) => <ReadinessCard key={label} label={label} check={check} />)}
            </div>
            {readiness.dataset_provenance && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
                <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-1 font-semibold text-amber-800">
                  {readiness.dataset_provenance.is_synthetic ? 'Synthetic dataset' : 'Not marked synthetic'}
                </span>
                <span className="break-all font-mono">{readiness.dataset_provenance.dataset_id}</span>
                <span>Seed {readiness.dataset_provenance.random_seed}</span>
                <span>Version {readiness.dataset_provenance.generator_version}</span>
                <span>As of {readiness.dataset_provenance.as_of_date}</span>
                <span>{readiness.dataset_provenance.historical_days} days</span>
              </div>
            )}
            <p className="mt-3 text-[11px] leading-5 text-slate-500">
              Readiness probes do not create evaluation or CrisisLab run records and do not write inventory, purchase orders or movements. The optimizer and simulation probes can take several seconds.
            </p>
          </>
        )}
        {!readiness && !loadingReadiness && !readinessError && (
          <EmptyState title="Readiness has not been checked" description="Refresh to run live health and service checks." />
        )}
      </SectionCard>

      <SectionCard
        title="Restore the reproducible demo baseline"
        description="Use a dedicated SQLite demo database. The default database is never eligible for this action."
      >
        <div className="flex items-start gap-3 rounded-md border border-sky-200 bg-sky-50 p-4 text-sm leading-6 text-sky-950">
          <ShieldAlert className="mt-0.5 shrink-0" size={18} />
          <p>
            Baseline seed 42, generator 1.1.0, 10 facilities, 20 medicines and 90 days through 2026-12-01.
            Restore replaces only that deterministic dataset, and is refused if its proposal, CrisisLab or evaluation history exists.
            Review records are preserved; use a fresh isolated database for a clean repeated demo.
          </p>
        </div>
        {restoreNotice && <p role="status" className="mt-3 rounded-md border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">{restoreNotice}</p>}
        {restoreError && <div className="mt-3"><ErrorState title="Demo baseline was not restored" message={restoreError} /></div>}

        {readiness?.demo_baseline_restore_enabled ? (
          <div className="mt-4 grid gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
            <label className="text-xs font-medium text-slate-600">
              Type <span className="font-mono">{RESTORE_CONFIRMATION}</span> to confirm
              <input
                type="text"
                value={restoreText}
                onChange={(event) => setRestoreText(event.target.value)}
                autoComplete="off"
                className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700"
              />
            </label>
            <button
              type="button"
              onClick={() => void restoreBaseline()}
              disabled={restoring || restoreText !== RESTORE_CONFIRMATION || !operatorIdentity || !operatorToken.trim()}
              className="inline-flex min-h-10 items-center justify-center gap-2 rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
            >
              <RefreshCw size={15} className={restoring ? 'animate-spin' : ''} />
              {restoring ? 'Restoring baseline…' : 'Restore isolated baseline'}
            </button>
            <p className="text-xs text-slate-500 md:col-span-2">{readiness.demo_baseline_restore_detail}</p>
            {!operatorIdentity && (
              <p className="text-xs text-amber-800 md:col-span-2">Verify a local operator token on Transfer Approvals before restoring the baseline.</p>
            )}
          </div>
        ) : (
          <div className="mt-4 space-y-3">
            <p className="text-sm font-medium text-slate-700">{readiness?.demo_baseline_restore_detail ?? 'Demo restore eligibility is not yet verified.'}</p>
            <pre className="overflow-x-auto rounded-md bg-slate-950 p-4 text-xs leading-5 text-slate-100">{`Set-Location backend
$env:MEDINEXUS_DATABASE_URL = 'sqlite:///./data/medinexus-demo.db'
$env:MEDINEXUS_DEMO_MODE = '1'
uvicorn app.main:create_app --factory --reload`}</pre>
            <p className="text-xs leading-5 text-slate-500">
              Start the API with a fresh <code>medinexus-demo*.db</code> file, then use the explicit confirmation above.
              The project’s default <code>medinexus.db</code> is intentionally excluded from restore.
            </p>
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="Guided walkthrough"
        description="Each stop links to a real page and uses evidence from the connected APIs. Actions that generate proposals, review decisions, simulations or evaluations remain operator-initiated."
      >
        <div className="space-y-3">
          {steps.map((step) => <DemoStepCard key={step.number} step={step} />)}
        </div>
        {optimizerError && (
          <div className="mt-4 space-y-3">
            <ErrorState title="Global optimization did not complete" message={optimizerError} />
            <button type="button" onClick={() => void runOptimizer()} disabled={runningOptimizer} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white">
              Retry optimizer
            </button>
          </div>
        )}
        {optimizerResult && (
          <div className="mt-4 space-y-4">
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard label="Solver status" value={optimizerResult.solver_status.replaceAll('_', ' ')} detail="Returned by the global resource optimizer" icon={CheckCircle2} tone={optimizerResult.solver_status === 'optimal' ? 'teal' : 'amber'} />
              <StatCard label="Global service level" value={`${(optimizerResult.network_metrics.network_service_level * 100).toFixed(2)}%`} detail="Projection under optimizer-selected allocations" icon={Sparkles} tone="teal" />
              <StatCard label="Selected transfers" value={optimizerResult.selected_transfers.length} detail="Optimizer recommendations; no stock is reserved" icon={Truck} tone="navy" />
              <StatCard label="Modeled transport cost" value={optimizerResult.network_metrics.transportation_cost.toFixed(2)} detail="Cost units are model estimates, not a quoted currency" icon={Warehouse} tone="amber" />
            </div>
            {optimizerResult.selected_transfers.length > 0 && (
              <SectionCard title="Selected transfer recommendations" description="Quantities retain their medicine and unit; these are not physical transfer instructions.">
                <ul className="space-y-2">
                  {optimizerResult.selected_transfers.map((transfer) => (
                    <li key={`${transfer.source_batch_id}-${transfer.receiver_facility_id}`} className="rounded-md border border-slate-200 px-3 py-2 text-xs leading-5 text-slate-700">
                      <span className="font-semibold">{transfer.medicine_name}</span>
                      {' · '}{transfer.allocated_quantity} {transfer.quantity_unit}
                      {' · '}{transfer.donor_facility_name} → {transfer.receiver_facility_name}
                      {' · batch '}{transfer.source_batch_code}
                      {' · ETA '}{transfer.expected_arrival_date}
                    </li>
                  ))}
                </ul>
              </SectionCard>
            )}
            <p className="text-xs leading-5 text-slate-500">{optimizerResult.limitations.join(' ')}</p>
          </div>
        )}
      </SectionCard>

      <SectionCard
        title="What is innovative—and what remains limited"
        description="Short explanations for a non-technical review. Evidence is derived from the connected synthetic dataset and service outputs."
      >
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[
            {
              title: 'Predictive Stockout Intelligence',
              problem: 'Surfaces facility–medicine pairs that may run short.',
              method: 'Chronological demand baselines are compared with usable stock and confirmed inbound.',
              evidence: 'Recent requested-demand history, inventory positions and forecast horizon.',
              limitation: 'Ninety-day synthetic demand; projections are not observed outcomes.',
              icon: ShieldAlert,
            },
            {
              title: 'Medicine Expiry Intelligence',
              problem: 'Identifies batches that are expired or approaching expiry.',
              method: 'Batch dates and quantities at risk are evaluated against the dataset rules.',
              evidence: 'Batch expiry dates, unreserved quantities and forecast demand.',
              limitation: 'Estimated wastage is a simulation measure, not confirmed disposal.',
              icon: PackageSearch,
            },
            {
              title: 'Global Resource Optimization',
              problem: 'Balances transfer recommendations across shared network constraints.',
              method: 'A constrained MILP is compared with greedy and do-nothing baselines.',
              evidence: 'Demand, inventory, expiry eligibility, donor safety stock and route capacity.',
              limitation: 'Synthetic route and cost assumptions; optimizer output is not dispatch.',
              icon: Truck,
            },
            {
              title: 'CrisisLab Digital Twin',
              problem: 'Explores potential effects of supply-chain disruptions.',
              method: 'Disruptions are applied to an isolated snapshot and strategies are compared.',
              evidence: 'Current synthetic inventory, orders, routes and selected disruption inputs.',
              limitation: 'Single-period scenario; no daily recovery trajectory is modeled.',
              icon: FlaskConical,
            },
            {
              title: 'AI Decision Intelligence',
              problem: 'Makes existing analytical evidence easier to query and interpret.',
              method: 'Deterministic intent routing calls an allowlisted set of backend analyses.',
              evidence: 'Responses and evidence references returned by those services.',
              limitation: 'No LLM provider is configured; responses are not autonomous actions.',
              icon: Sparkles,
            },
            {
              title: 'Human Approval Workflow',
              problem: 'Adds operator review and traceable decisions to recommendations.',
              method: 'Approval or rejection records a reason and append-only application audit event.',
              evidence: 'Saved optimizer snapshot, proposal state and review event history.',
              limitation: 'Operator labels are unverified; approval does not move medicine.',
              icon: ClipboardCheck,
            },
            {
              title: 'Research Evaluation Lab',
              problem: 'Measures forecasting and optimization behavior reproducibly.',
              method: 'Chronological holdouts and identical-snapshot strategy benchmarks.',
              evidence: 'Persisted run configuration, dataset provenance and solver results.',
              limitation: 'One synthetic dataset is not generalization; some ablations are unsupported.',
              icon: CheckCircle2,
            },
          ].map(({ title, problem, method, evidence: evidenceDescription, limitation, icon: Icon }) => (
            <article key={title} className="rounded-md border border-slate-200 bg-white p-4">
              <div className="flex items-center gap-2">
                <span className="flex h-8 w-8 items-center justify-center rounded-md bg-[#edf7f5] text-[#176a66]"><Icon size={16} /></span>
                <h3 className="text-sm font-semibold text-[#102b3a]">{title}</h3>
              </div>
              <dl className="mt-3 space-y-2 text-xs leading-5">
                <div><dt className="font-semibold text-slate-500">Problem</dt><dd className="text-slate-700">{problem}</dd></div>
                <div><dt className="font-semibold text-slate-500">How it works</dt><dd className="text-slate-700">{method}</dd></div>
                <div><dt className="font-semibold text-slate-500">Evidence</dt><dd className="text-slate-700">{evidenceDescription}</dd></div>
                <div><dt className="font-semibold text-slate-500">Limitation</dt><dd className="text-slate-600">{limitation}</dd></div>
              </dl>
            </article>
          ))}
        </div>
      </SectionCard>

      {datasetId && !loadingEvidence && !evidence && (
        <EmptyState title="Demo evidence is not loaded" description="Refresh the page to request the current API evidence." />
      )}
    </div>
  )
}
