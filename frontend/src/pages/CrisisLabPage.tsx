import { useEffect, useMemo, useRef, useState } from 'react'
import { useOutletContext } from 'react-router-dom'
import { Activity, AlertTriangle, RefreshCw, Route, Warehouse } from 'lucide-react'
import { ErrorState, EmptyState, LoadingState } from '../components/States'
import type { ApiLayoutContext } from '../components/AppLayout'
import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'
import { runForCurrentSession, type AuthRouteScope } from '../lib/authSession'
import { getExpiryIntelligence, getStockoutRisks, getTransferEligibility, runCrisisLab } from '../lib/api'
import type {
  CrisisLabRunRequest,
  CrisisLabRunResponse,
  ExpiryIntelligenceResponse,
  StockoutRiskResponse,
  TransferEligibilityResponse,
} from '../types/api'

type ScenarioKind = 'demand_surge' | 'route_outage' | 'facility_outage' | 'batch_expiry'

interface ScenarioOption {
  id: string
  label: string
}

interface ScenarioSources {
  risks: StockoutRiskResponse
  eligibility: TransferEligibilityResponse
  expiry: ExpiryIntelligenceResponse
}

function messageOf(error: unknown): string {
  if (typeof error === 'object' && error !== null && 'message' in error) {
    return String(error.message)
  }
  return 'The CrisisLab request could not be completed.'
}

function scenarioOptions(kind: ScenarioKind, sources: ScenarioSources | null): ScenarioOption[] {
  if (!sources) return []
  if (kind === 'demand_surge') {
    return [...new Map(sources.risks.risks.map((risk) => [
      risk.medicine_id,
      { id: risk.medicine_id, label: `${risk.medicine_name} · ${risk.quantity_unit}` },
    ])).values()].sort((left, right) => left.label.localeCompare(right.label))
  }
  if (kind === 'route_outage') {
    return [...new Set(sources.eligibility.edges.flatMap((edge) => edge.route_id ? [edge.route_id] : []))]
      .sort()
      .map((id) => ({ id, label: id }))
  }
  if (kind === 'facility_outage') {
    return [...new Map(sources.risks.risks.map((risk) => [
      risk.facility_id,
      { id: risk.facility_id, label: risk.facility_name },
    ])).values()].sort((left, right) => left.label.localeCompare(right.label))
  }
  return sources.expiry.batches
    .filter((batch) => batch.status !== 'expired' && batch.quantity_on_hand > 0)
    .map((batch) => ({
      id: batch.batch_id,
      label: `${batch.batch_code} · ${batch.medicine_name} · ${batch.facility_name}`,
    }))
    .sort((left, right) => left.label.localeCompare(right.label))
}

function strategyLabel(strategy: string): string {
  if (strategy === 'do_nothing') return 'Do Nothing'
  if (strategy === 'greedy') return 'Greedy Redistribution'
  if (strategy === 'global_milp') return 'Global MILP Optimization'
  return strategy
}

export function CrisisLabPage() {
  const {
    apiStatus,
    datasetId,
    operatorToken,
    operatorIdentity,
    authSessionGeneration,
    createAuthRouteScope,
  } = useOutletContext<ApiLayoutContext>()
  const [sources, setSources] = useState<ScenarioSources | null>(null)
  const [loadingSources, setLoadingSources] = useState(false)
  const [sourceError, setSourceError] = useState<string | null>(null)
  const [scenarioKind, setScenarioKind] = useState<ScenarioKind>('demand_surge')
  const [scenarioEntityId, setScenarioEntityId] = useState('')
  const [surgePercent, setSurgePercent] = useState(20)
  const [running, setRunning] = useState(false)
  const [runError, setRunError] = useState<string | null>(null)
  const [result, setResult] = useState<CrisisLabRunResponse | null>(null)
  const sourcesDatasetRequested = useRef<string | null>(null)
  const routeScopeRef = useRef<AuthRouteScope | null>(null)

  useEffect(() => {
    const routeScope = createAuthRouteScope()
    routeScopeRef.current = routeScope
    return () => {
      routeScope.dispose()
      if (routeScopeRef.current === routeScope) routeScopeRef.current = null
      sourcesDatasetRequested.current = null
    }
  }, [createAuthRouteScope])

  useEffect(() => {
    setRunning(false)
  }, [authSessionGeneration])

  const loadSources = async () => {
    if (!datasetId) return
    setLoadingSources(true)
    setSourceError(null)
    setSources(null)
    setResult(null)
    setRunError(null)
    try {
      const [risks, eligibility, expiry] = await Promise.all([
        getStockoutRisks(datasetId),
        getTransferEligibility(datasetId),
        getExpiryIntelligence(datasetId),
      ])
      setSources({ risks, eligibility, expiry })
    } catch (error) {
      setSourceError(messageOf(error))
    } finally {
      setLoadingSources(false)
    }
  }

  useEffect(() => {
    if (datasetId && sourcesDatasetRequested.current !== datasetId) {
      sourcesDatasetRequested.current = datasetId
      void loadSources()
    }
  }, [datasetId])

  const options = useMemo(
    () => scenarioOptions(scenarioKind, sources),
    [scenarioKind, sources],
  )

  useEffect(() => {
    if (!options.some((option) => option.id === scenarioEntityId)) {
      setScenarioEntityId(options[0]?.id ?? '')
    }
  }, [options, scenarioEntityId])

  const submitScenario = async () => {
    if (!datasetId || !scenarioEntityId) return
    if (!operatorIdentity || !operatorToken.trim()) {
      setRunError('Verify a local operator token on Transfer Approvals before running a simulation.')
      return
    }
    const session = routeScopeRef.current?.capture()
    if (!session?.isCurrent()) return
    const request: CrisisLabRunRequest = {
      dataset_id: datasetId,
      demand_surges: scenarioKind === 'demand_surge'
        ? [{ medicine_id: scenarioEntityId, percentage: surgePercent }]
        : [],
      route_outages: scenarioKind === 'route_outage'
        ? [{ route_id: scenarioEntityId }]
        : [],
      facility_outages: scenarioKind === 'facility_outage'
        ? [{ facility_id: scenarioEntityId }]
        : [],
      batch_expiries: scenarioKind === 'batch_expiry'
        ? [{ batch_id: scenarioEntityId }]
        : [],
    }

    setRunning(true)
    setRunError(null)
    setResult(null)
    try {
      const response = await runForCurrentSession(
        session,
        () => runCrisisLab(request, operatorToken),
      )
      if (response !== undefined && session.isCurrent()) setResult(response)
    } catch (error) {
      if (session.isCurrent()) setRunError(messageOf(error))
    } finally {
      if (session.isCurrent()) setRunning(false)
    }
  }

  const medicineName = (medicineId: string) =>
    sources?.risks.risks.find((risk) => risk.medicine_id === medicineId)?.medicine_name ?? medicineId
  const facilityName = (facilityId: string) =>
    sources?.risks.risks.find((risk) => risk.facility_id === facilityId)?.facility_name ?? facilityId

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="CrisisLab"
        description="Apply a disruption to an isolated synthetic snapshot and compare the existing redistribution strategies."
        actions={(
          <button
            type="button"
            onClick={() => void loadSources()}
            disabled={loadingSources || !datasetId}
            className="inline-flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw size={14} className={loadingSources ? 'animate-spin' : ''} />
            Refresh scenario inputs
          </button>
        )}
      />

      <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
        Synthetic simulation only. CrisisLab evaluates disruptions on an isolated snapshot;
        it does not change inventory, purchase orders, routes, or physical stock.
      </div>

      {apiStatus === 'checking' && !datasetId && <LoadingState label="Checking the backend and dataset..." />}
      {apiStatus === 'unavailable' && !datasetId && (
        <ErrorState title="CrisisLab cannot connect to the API" message="Check that the backend is running, then retry the connection from Demo Center." />
      )}
      {apiStatus === 'connected' && !datasetId && (
        <EmptyState title="No dataset is available" description="Restore or generate a synthetic dataset before configuring a disruption." />
      )}
      {loadingSources && !sources && <LoadingState label="Loading real scenario inputs..." />}
      {sourceError && (
        <div className="space-y-3">
          <ErrorState title="CrisisLab inputs could not be loaded" message={sourceError} />
          <button type="button" onClick={() => void loadSources()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white">
            Retry inputs
          </button>
        </div>
      )}

      {sources && (
        <>
          <div className="flex flex-wrap items-center gap-3 rounded-md border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600">
            <span className="font-medium text-slate-700">Dataset: {sources.risks.dataset_id}</span>
            <StatusBadge status="medium" label="Synthetic scenario" />
            <span>As of {sources.risks.as_of_date}</span>
            <span>Scenario options are loaded from this dataset; no example entities are fabricated.</span>
          </div>

          <SectionCard
            title="Configure a disruption"
            description="Choose one current medicine, route, facility, or inventory batch from the connected dataset."
          >
            <div className="grid gap-4 md:grid-cols-3 md:items-end">
              <label className="text-xs font-medium text-slate-600">
                Disruption type
                <select
                  value={scenarioKind}
                  onChange={(event) => {
                    setScenarioKind(event.target.value as ScenarioKind)
                    setResult(null)
                    setRunError(null)
                  }}
                  className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700"
                >
                  <option value="demand_surge">Demand surge</option>
                  <option value="route_outage">Route outage</option>
                  <option value="facility_outage">Facility outage</option>
                  <option value="batch_expiry">Batch expiry</option>
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                {scenarioKind === 'demand_surge'
                  ? 'Medicine'
                  : scenarioKind === 'route_outage'
                    ? 'Route'
                    : scenarioKind === 'facility_outage'
                      ? 'Facility'
                      : 'Batch'}
                <select
                  value={scenarioEntityId}
                  onChange={(event) => {
                    setScenarioEntityId(event.target.value)
                    setResult(null)
                    setRunError(null)
                  }}
                  disabled={options.length === 0}
                  className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700 disabled:bg-slate-100"
                >
                  {options.length === 0 && <option value="">No matching source records</option>}
                  {options.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
                </select>
              </label>
              {scenarioKind === 'demand_surge' ? (
                <div>
                  <label className="text-xs font-medium text-slate-600">
                    Demand increase
                    <span className="mt-2 flex items-center gap-2">
                      <input
                        type="number"
                        min={1}
                        max={500}
                        value={surgePercent}
                        onChange={(event) => {
                          setSurgePercent(Number(event.target.value))
                          setResult(null)
                          setRunError(null)
                        }}
                        className="block w-full rounded-md border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700"
                      />
                      <span className="text-sm text-slate-500">%</span>
                    </span>
                  </label>
                  {(surgePercent < 1 || surgePercent > 500) && (
                    <p className="mt-1 text-xs text-rose-700">Enter a value between 1% and 500%.</p>
                  )}
                </div>
              ) : (
                <div className="text-xs leading-5 text-slate-500">
                  The event will affect only the selected source record in the simulation snapshot.
                </div>
              )}
            </div>
            <div className="mt-5 flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={() => void submitScenario()}
                disabled={!datasetId || !scenarioEntityId || running || loadingSources || (scenarioKind === 'demand_surge' && (surgePercent < 1 || surgePercent > 500))}
                className="inline-flex min-h-10 items-center gap-2 rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
              >
                <Activity size={16} />
                {running ? 'Simulating…' : 'Run CrisisLab scenario'}
              </button>
              {result && <span className="text-xs text-slate-500">Run {result.run_id}</span>}
            </div>
          </SectionCard>
        </>
      )}

      {runError && (
        <div className="space-y-3">
          <ErrorState title="CrisisLab scenario failed" message={runError} />
          <button type="button" onClick={() => void submitScenario()} disabled={running} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
            Retry scenario
          </button>
        </div>
      )}

      {running && <LoadingState label="Running the isolated disruption and strategy comparison..." />}

      {result && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label="Baseline service level"
              value={`${(result.baseline_situation.network_service_level * 100).toFixed(2)}%`}
              detail="Before applying the selected disruption"
              icon={Activity}
              tone="teal"
            />
            <StatCard
              label="Disrupted service level"
              value={`${(result.disrupted_situation.network_service_level * 100).toFixed(2)}%`}
              detail="After disruption, before redistribution"
              icon={AlertTriangle}
              tone="amber"
            />
            <StatCard
              label="Affected records"
              value={result.affected_facilities_and_medicines.length}
              detail="CrisisLab explanatory records returned"
              icon={Warehouse}
              tone="navy"
            />
            <StatCard
              label="Solver status"
              value={result.solver_status.replaceAll('_', ' ')}
              detail="Reported by the simulation"
              icon={Route}
              tone={result.solver_status === 'optimal' ? 'teal' : 'amber'}
            />
          </div>

          <SectionCard
            title="Redistribution strategy comparison"
            description="Service and modeled transport cost are shown per strategy. Transfer quantities are listed by medicine and unit below, never pooled across unlike items."
          >
            <div className="grid gap-3 lg:grid-cols-3">
              {result.strategy_results.map((strategy) => (
                <article key={strategy.strategy} className="rounded-md border border-slate-200 bg-slate-50 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-[#102b3a]">{strategyLabel(strategy.strategy)}</h3>
                    <StatusBadge
                      status={strategy.solver_status === 'optimal' ? 'low' : 'medium'}
                      label={strategy.solver_status.replaceAll('_', ' ')}
                    />
                  </div>
                  <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
                    <div>
                      <dt className="text-slate-500">Service level</dt>
                      <dd className="mt-1 text-lg font-semibold tabular-nums text-[#102b3a]">{(strategy.network_service_level * 100).toFixed(2)}%</dd>
                    </div>
                    <div>
                      <dt className="text-slate-500">Modeled transport cost</dt>
                      <dd className="mt-1 text-lg font-semibold tabular-nums text-[#102b3a]">{strategy.transportation_cost.toFixed(2)}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-500">Facilities protected</dt>
                      <dd className="mt-1 font-semibold tabular-nums text-slate-800">{strategy.facilities_protected_from_projected_stockouts}</dd>
                    </div>
                    <div>
                      <dt className="text-slate-500">Selected transfers</dt>
                      <dd className="mt-1 font-semibold tabular-nums text-slate-800">{strategy.selected_transfer_details.length}</dd>
                    </div>
                  </dl>
                  {strategy.selected_transfer_details.length > 0 && (
                    <ul className="mt-4 space-y-2 border-t border-slate-200 pt-3">
                      {strategy.selected_transfer_details.map((transfer) => (
                        <li key={`${transfer.source_batch_id}-${transfer.receiver_facility_id}`} className="text-xs leading-5 text-slate-600">
                          {medicineName(transfer.medicine_id)}: {transfer.allocated_quantity} {transfer.quantity_unit} · {facilityName(transfer.donor_facility_id)} → {facilityName(transfer.receiver_facility_id)}
                        </li>
                      ))}
                    </ul>
                  )}
                  <p className="mt-3 text-xs leading-5 text-slate-500">{strategy.explanation}</p>
                </article>
              ))}
            </div>
          </SectionCard>

          <SectionCard title="Scenario evidence and limitations">
            <div className="grid gap-5 md:grid-cols-2">
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Affected records</h3>
                <ul className="mt-2 space-y-2 text-sm leading-5 text-slate-700">
                  {result.affected_facilities_and_medicines.map((item) => <li key={item}>{item}</li>)}
                </ul>
              </div>
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Assumptions and limitations</h3>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-5 text-slate-600">
                  {[...result.assumptions, ...result.limitations].map((item) => <li key={item}>{item}</li>)}
                </ul>
              </div>
            </div>
          </SectionCard>
        </>
      )}
    </div>
  )
}
