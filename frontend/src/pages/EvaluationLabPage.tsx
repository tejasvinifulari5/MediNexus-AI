import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useOutletContext } from 'react-router-dom'
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { CircleAlert, Clock3, Database, FlaskConical, Play, RefreshCw } from 'lucide-react'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import type { ApiLayoutContext } from '../components/AppLayout'
import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { StatCard } from '../components/StatCard'
import { runForCurrentSession, type AuthRouteScope } from '../lib/authSession'
import { getEvaluationRun, getEvaluationRuns, runEvaluation } from '../lib/api'
import type {
  EvaluationRunResponse,
  EvaluationRunSummary,
  ForecastGroupComparison,
  ForecastMethodResult,
} from '../types/api'

function messageOf(reason: unknown) {
  if (
    typeof reason === 'object'
    && reason !== null
    && 'message' in reason
    && typeof reason.message === 'string'
  ) return reason.message
  if (reason instanceof Error) return reason.message
  return 'The evaluation request could not be completed.'
}

function formatDate(value: string | null | undefined) {
  if (!value) return '—'
  const parsed = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(parsed.getTime())
    ? '—'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(parsed)
}

function formatTimestamp(value: string) {
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime())
    ? '—'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(parsed)
}

function formatNumber(value: number | null | undefined, digits = 3) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)
}

function formatPercent(value: number | null | undefined, digits = 1) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(digits)}%`
}

function formatQuantity(value: number | null | undefined, unit: string) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${formatNumber(value, 2)} ${unit}`
}

function strategyLabel(strategy: string) {
  if (strategy === 'do_nothing') return 'Do Nothing'
  if (strategy === 'global_milp') return 'Global MILP'
  if (strategy === 'greedy') return 'Greedy'
  return strategy.replaceAll('_', ' ')
}

function methodLabel(method: string) {
  if (method === 'naive') return 'Naive baseline'
  if (method === 'moving_average') return 'SMA-7 baseline'
  if (method === 'trend_adjusted_moving_average') return 'Trend-adjusted moving average'
  return method.replaceAll('_', ' ')
}

function MetricTable({
  group,
}: {
  group: ForecastGroupComparison
}) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-left text-sm">
        <thead className="border-b border-slate-200 text-[11px] uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-3 py-2 font-semibold">Method</th>
            <th className="px-3 py-2 font-semibold">Test MAE</th>
            <th className="px-3 py-2 font-semibold">Test RMSE</th>
            <th className="px-3 py-2 font-semibold">Test WAPE</th>
            <th className="px-3 py-2 font-semibold">Series / observations</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {group.methods.map((method: ForecastMethodResult) => (
            <tr key={method.forecast_method}>
              <td className="px-3 py-3 font-medium text-slate-800">
                {methodLabel(method.forecast_method)}
                {group.best_by_test_mae === method.forecast_method && (
                  <span className="ml-2 rounded-full bg-teal-50 px-2 py-1 text-[10px] font-semibold text-teal-800">
                    Lowest test MAE
                  </span>
                )}
              </td>
              <td className="px-3 py-3 tabular-nums">{formatNumber(method.metrics.mae)}</td>
              <td className="px-3 py-3 tabular-nums">{formatNumber(method.metrics.rmse)}</td>
              <td className="px-3 py-3 tabular-nums">
                {method.metrics.wape_defined
                  ? formatPercent(method.metrics.wape)
                  : 'Undefined (zero actual demand)'}
              </td>
              <td className="px-3 py-3 text-slate-600">
                {method.evaluated_series_count} / {method.test_observations}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-3 text-xs text-slate-500">
        Errors are macro-averaged within this quantity unit across identical chronological test windows.
        MAE and RMSE retain the unit shown above; WAPE is averaged only over series with nonzero test demand.
      </p>
    </div>
  )
}

function ComparisonTable({
  headers,
  rows,
}: {
  headers: string[]
  rows: Array<{ key: string; cells: React.ReactNode[] }>
}) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full text-left text-sm">
        <thead className="border-b border-slate-200 text-[11px] uppercase tracking-wide text-slate-500">
          <tr>{headers.map((header) => <th key={header} className="px-3 py-2 font-semibold">{header}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((row) => (
            <tr key={row.key}>
              {row.cells.map((cell, index) => (
                <td key={`${row.key}-${index}`} className="px-3 py-3 align-top text-slate-700">{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function EvaluationLabPage() {
  const {
    apiStatus,
    datasetId,
    refreshStatus,
    operatorToken,
    operatorIdentity,
    authSessionGeneration,
    createAuthRouteScope,
  } = useOutletContext<ApiLayoutContext>()
  const [history, setHistory] = useState<EvaluationRunSummary[]>([])
  const [selectedRun, setSelectedRun] = useState<EvaluationRunResponse | null>(null)
  const [selectedScenarioId, setSelectedScenarioId] = useState('')
  const [selectedUnit, setSelectedUnit] = useState('')
  const [loadingHistory, setLoadingHistory] = useState(true)
  const [loadingRun, setLoadingRun] = useState(false)
  const [running, setRunning] = useState(false)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [runError, setRunError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const routeScopeRef = useRef<AuthRouteScope | null>(null)

  useEffect(() => {
    const routeScope = createAuthRouteScope()
    routeScopeRef.current = routeScope
    return () => {
      routeScope.dispose()
      if (routeScopeRef.current === routeScope) routeScopeRef.current = null
    }
  }, [createAuthRouteScope])

  useEffect(() => {
    if (!operatorIdentity) setRunning(false)
  }, [authSessionGeneration, operatorIdentity])

  const loadHistory = useCallback(async (selectedDataset: string) => {
    setLoadingHistory(true)
    setHistoryError(null)
    if (!operatorIdentity || !operatorToken.trim()) {
      setHistoryError('Verify a local operator token to load evaluation history.')
      setLoadingHistory(false)
      return null
    }
    try {
      const response = await getEvaluationRuns(selectedDataset, operatorToken)
      setHistory(response.runs)
      return response.runs
    } catch (reason) {
      setHistoryError(messageOf(reason))
      return null
    } finally {
      setLoadingHistory(false)
    }
  }, [operatorIdentity, operatorToken])

  const loadRun = useCallback(async (runId: string) => {
    setLoadingRun(true)
    setRunError(null)
    if (!operatorIdentity || !operatorToken.trim()) {
      setRunError('Verify a local operator token to load evaluation results.')
      setLoadingRun(false)
      return
    }
    try {
      const response = await getEvaluationRun(runId, operatorToken)
      setSelectedRun(response)
      setSelectedScenarioId(
        response.crisis.scenarios.find((scenario) => scenario.status === 'completed')?.scenario_id ?? '',
      )
      setSelectedUnit(response.forecasting.by_quantity_unit[0]?.quantity_unit ?? '')
    } catch (reason) {
      setRunError(messageOf(reason))
    } finally {
      setLoadingRun(false)
    }
  }, [operatorIdentity, operatorToken])

  const retryHistory = async () => {
    if (!datasetId) return
    const runs = await loadHistory(datasetId)
    if (runs && runs.length > 0) {
      await loadRun(runs[0].run_id)
    }
  }

  useEffect(() => {
    let active = true
    if (!datasetId) {
      setHistory([])
      setSelectedRun(null)
      setLoadingHistory(false)
      return () => { active = false }
    }
    setLoadingHistory(true)
    setHistoryError(null)
    if (!operatorIdentity || !operatorToken.trim()) {
      setHistory([])
      setSelectedRun(null)
      setHistoryError('Verify a local operator token to load evaluation history.')
      setLoadingHistory(false)
      return () => { active = false }
    }
    void getEvaluationRuns(datasetId, operatorToken)
      .then(async (response) => {
        if (!active) return
        setHistory(response.runs)
        if (response.runs.length > 0) {
          setLoadingRun(true)
          try {
            const latest = await getEvaluationRun(response.runs[0].run_id, operatorToken)
            if (!active) return
            setSelectedRun(latest)
            setSelectedScenarioId(
              latest.crisis.scenarios.find((scenario) => scenario.status === 'completed')?.scenario_id ?? '',
            )
            setSelectedUnit(latest.forecasting.by_quantity_unit[0]?.quantity_unit ?? '')
          } catch (reason) {
            if (active) setRunError(messageOf(reason))
          } finally {
            if (active) setLoadingRun(false)
          }
        } else {
          setSelectedRun(null)
        }
      })
      .catch((reason: unknown) => {
        if (active) setHistoryError(messageOf(reason))
      })
      .finally(() => {
        if (active) setLoadingHistory(false)
      })
    return () => { active = false }
  }, [datasetId, operatorIdentity, operatorToken])

  const runSuite = async () => {
    if (!datasetId) return
    if (!operatorIdentity || !operatorToken.trim()) {
      setRunError('Verify a local operator token on Transfer Approvals before running an evaluation.')
      return
    }
    const session = routeScopeRef.current?.capture()
    if (!session?.isCurrent()) return
    setRunning(true)
    setRunError(null)
    setHistoryError(null)
    setNotice(null)
    try {
      const result = await runForCurrentSession(
        session,
        () => runEvaluation(datasetId, operatorToken),
      )
      if (result === undefined || !session.isCurrent()) return
      setSelectedRun(result)
      setSelectedScenarioId(
        result.crisis.scenarios.find((scenario) => scenario.status === 'completed')?.scenario_id ?? '',
      )
      setSelectedUnit(result.forecasting.by_quantity_unit[0]?.quantity_unit ?? '')
      if (!session.isCurrent()) return
      const runs = await loadHistory(datasetId)
      if (!session.isCurrent()) return
      if (runs === null) {
        setNotice(`Evaluation ${result.run_id} completed and saved; run history could not be refreshed.`)
      } else {
        setNotice('Evaluation completed and saved. Results are from synthetic data only.')
      }
    } catch (reason) {
      if (session.isCurrent()) setRunError(messageOf(reason))
    } finally {
      if (session.isCurrent()) setRunning(false)
    }
  }

  const refresh = async () => {
    await refreshStatus()
    if (!datasetId) return
    const runs = await loadHistory(datasetId)
    if (runs && selectedRun) {
      await loadRun(selectedRun.run_id)
    }
  }

  const activeScenario = selectedRun?.crisis.scenarios.find(
    (scenario) => scenario.scenario_id === selectedScenarioId,
  )
  const activeForecastGroup = selectedRun?.forecasting.by_quantity_unit.find(
    (group) => group.quantity_unit === selectedUnit,
  )
  const activeRollingGroup = selectedRun?.forecasting.rolling_origin?.by_quantity_unit.find(
    (group) => group.quantity_unit === selectedUnit,
  )
  const serviceChartData = selectedRun?.optimization.strategies.map((strategy) => ({
    strategy: strategyLabel(strategy.strategy),
    serviceLevel: Number((strategy.network_service_level * 100).toFixed(2)),
  })) ?? []
  const scenarioChartData = activeScenario?.strategies.map((strategy) => ({
    strategy: strategyLabel(strategy.strategy),
    serviceLevel: Number((strategy.network_service_level * 100).toFixed(2)),
  })) ?? []
  const sortedHistory = useMemo(
    () => [...history].sort((a, b) => b.executed_at.localeCompare(a.executed_at)),
    [history],
  )

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Evaluation Lab"
        description="Reproducible, chronological benchmarks of existing forecasting, redistribution and disruption simulations."
        actions={(
          <>
            <button
              type="button"
              onClick={() => void refresh()}
              disabled={loadingHistory || running}
              className="inline-flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-60"
            >
              <RefreshCw size={14} className={loadingHistory ? 'animate-spin' : ''} />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => void runSuite()}
              disabled={!datasetId || running || loadingHistory}
              className="inline-flex items-center gap-2 rounded-md bg-[#176a66] px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Play size={14} className={running ? 'animate-pulse' : ''} />
              {running ? 'Running suite…' : 'Run evaluation'}
            </button>
          </>
        )}
      />

      <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
        Synthetic-data evaluation only. Results are simulation measurements, not clinical validation,
        real-world stockout reduction, statistical significance, or evidence of generalization.
        Evaluation runs do not alter inventory, purchase orders, or inventory movements.
      </div>

      {!datasetId && apiStatus === 'checking' && <ExplorerLoadingState />}
      {!datasetId && apiStatus === 'unavailable' && (
        <div className="space-y-3">
          <ErrorState title="Dataset provenance is unavailable" message="Connect to the backend to select a synthetic dataset." />
          <button type="button" onClick={() => void refreshStatus()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white">
            Retry API connection
          </button>
        </div>
      )}
      {!datasetId && apiStatus === 'connected' && (
        <EmptyState title="No dataset available" description="Generate or restore a synthetic dataset before running an evaluation." />
      )}

      {datasetId && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600">
          <span className="inline-flex items-center gap-1.5 font-medium text-slate-700"><Database size={14} /> Dataset: {datasetId}</span>
          {selectedRun && (
            <>
              <span className="rounded-full bg-amber-50 px-2 py-1 font-semibold text-amber-800">Synthetic</span>
              <span>Seed {selectedRun.dataset_seed}</span>
              <span>Generator {selectedRun.generator_version}</span>
              <span>As of {formatDate(selectedRun.as_of_date)}</span>
              <span className="break-all font-mono text-[10px]">Snapshot {selectedRun.source_snapshot_hash.slice(0, 16)}…</span>
            </>
          )}
          {!selectedRun && <span>Only newly executed runs appear in history; no experiment records are fabricated.</span>}
        </div>
      )}

      {notice && <p role="status" className="rounded-md border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">{notice}</p>}
      {historyError && (
        <div className="space-y-3">
          <ErrorState title="Experiment history could not be loaded" message={historyError} />
          <button type="button" onClick={() => void retryHistory()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white">Retry history</button>
        </div>
      )}
      {runError && (
        <div className="space-y-3">
          <ErrorState title={running ? 'Evaluation failed' : 'Selected run could not be loaded'} message={runError} />
          {selectedRun && <button type="button" onClick={() => void loadRun(selectedRun.run_id)} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white">Retry results</button>}
        </div>
      )}
      {loadingHistory && !selectedRun && <ExplorerLoadingState />}
      {loadingRun && <ExplorerLoadingState />}

      {selectedRun && !loadingRun && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Forecast series evaluated" value={selectedRun.forecasting.evaluated_series_count} detail="Same 14-day chronological holdout per series" icon={FlaskConical} tone="teal" />
            <StatCard label="Insufficient series" value={selectedRun.forecasting.insufficient_data_series_count} detail="No scores reported where holdout requirements fail" icon={CircleAlert} tone="amber" />
            <StatCard label="Global MILP status" value={selectedRun.optimization.solver_status.replaceAll('_', ' ')} detail="Solver status retained as returned by the optimizer" icon={Database} tone={selectedRun.optimization.solver_status === 'optimal' ? 'teal' : 'rose'} />
            <StatCard label="Crisis scenarios completed" value={`${selectedRun.crisis_scenario_count} / ${selectedRun.crisis.scenarios.length}`} detail="Demand, supply, route, facility, expiry and combined configurations" icon={Clock3} tone="navy" />
          </div>

          <SectionCard
            title="Experiment history"
            description="Select a saved evaluation to inspect its recorded dataset provenance, configuration and measured outputs."
            actions={<span className="text-xs text-slate-500">{sortedHistory.length} saved run(s)</span>}
          >
            {sortedHistory.length === 0 ? (
              <EmptyState title="No evaluation runs yet" description="Run the suite to create the first real result record for this dataset." />
            ) : (
              <div className="space-y-2">
                {sortedHistory.map((run) => (
                  <button
                    key={run.run_id}
                    type="button"
                    onClick={() => void loadRun(run.run_id)}
                    aria-current={run.run_id === selectedRun.run_id ? 'true' : undefined}
                    className={`grid w-full gap-2 rounded-md border p-3 text-left sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_auto] sm:items-center ${
                      run.run_id === selectedRun.run_id
                        ? 'border-teal-300 bg-teal-50/60'
                        : 'border-slate-200 hover:bg-slate-50'
                    }`}
                  >
                    <span className="min-w-0">
                      <span className="block truncate text-xs font-semibold text-slate-800">{run.run_id}</span>
                      <span className="mt-1 block text-xs text-slate-500">
                        Seed {run.dataset_seed} · {run.generator_version} · as of {formatDate(run.as_of_date)}
                      </span>
                    </span>
                    <span className="text-xs text-slate-600">
                      {formatTimestamp(run.executed_at)} · {run.forecasting_evaluated_series} forecast series · Solver {run.optimizer_solver_status}
                    </span>
                    <span className="rounded-full bg-amber-50 px-2 py-1 text-center text-[10px] font-semibold text-amber-800">Synthetic</span>
                  </button>
                ))}
              </div>
            )}
          </SectionCard>

          <SectionCard
            title="Forecasting performance"
            description={`Naive, moving-average and trend-adjusted methods are compared on identical chronological windows: ${selectedRun.configuration.forecasting_validation_horizon_days}-day validation then ${selectedRun.configuration.forecasting_evaluation_horizon_days}-day test; ${selectedRun.configuration.forecasting_minimum_training_observations} training observations minimum.`}
            actions={<span className="text-xs text-slate-500">Run {formatTimestamp(selectedRun.executed_at)}</span>}
          >
            {selectedRun.forecasting.by_quantity_unit.length === 0 ? (
              <EmptyState title="No forecast units available" description="The dataset did not return medicine quantity units for comparison." />
            ) : (
              <div className="space-y-5">
                <label className="block max-w-sm text-xs font-medium text-slate-600">
                  Compare within quantity unit
                  <select
                    value={activeForecastGroup?.quantity_unit ?? ''}
                    onChange={(event) => setSelectedUnit(event.target.value)}
                    className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
                  >
                    {selectedRun.forecasting.by_quantity_unit.map((group) => (
                      <option key={group.quantity_unit} value={group.quantity_unit}>{group.quantity_unit}</option>
                    ))}
                  </select>
                </label>
                {activeForecastGroup && (
                  <>
                    <div className="flex flex-wrap gap-3 text-xs text-slate-600">
                      <span>{activeForecastGroup.evaluated_series_count} evaluated series</span>
                      <span>{activeForecastGroup.insufficient_data_series_count} insufficient series</span>
                      {activeForecastGroup.best_by_test_mae && (
                        <span className="font-semibold text-teal-800">
                          Lowest macro test MAE: {methodLabel(activeForecastGroup.best_by_test_mae)}
                        </span>
                      )}
                    </div>
                    <MetricTable group={activeForecastGroup} />
                  </>
                )}
                {selectedRun.forecasting.rolling_origin && activeRollingGroup && (
                  <section className="rounded-md border border-teal-100 bg-teal-50/50 p-4">
                    <h3 className="text-sm font-semibold text-[#102b3a]">Rolling-origin backtest</h3>
                    <p className="mt-1 text-xs leading-5 text-slate-600">
                      {selectedRun.forecasting.rolling_origin.horizon_days}-day future windows, advancing
                      by {selectedRun.forecasting.rolling_origin.step_days} days after at least{' '}
                      {selectedRun.forecasting.rolling_origin.minimum_training_observations} training
                      observations. Results are macro-averaged per series for {selectedUnit}; the
                      SMA-7 baseline is the existing moving-average method.
                    </p>
                    <p className="mt-2 text-xs text-slate-600">
                      {activeRollingGroup.evaluated_series_count} evaluated series ·{' '}
                      {activeRollingGroup.insufficient_data_series_count} insufficient ·{' '}
                      {activeRollingGroup.origins_per_series} origins per evaluated series
                    </p>
                    {activeRollingGroup.evaluated_series_count === 0 ? (
                      <p className="mt-3 text-sm text-slate-600">
                        No rolling-origin metrics are reported because the available complete
                        history does not meet the minimum origin requirement.
                      </p>
                    ) : (
                      <div className="mt-3 overflow-x-auto">
                        <table className="min-w-full text-left text-xs">
                          <thead className="border-b border-teal-100 uppercase tracking-wide text-slate-500">
                            <tr>
                              <th className="px-2 py-2 font-semibold">Method</th>
                              <th className="px-2 py-2 font-semibold">Macro MAE</th>
                              <th className="px-2 py-2 font-semibold">Macro RMSE</th>
                              <th className="px-2 py-2 font-semibold">MAE difference vs SMA-7</th>
                              <th className="px-2 py-2 font-semibold">RMSE difference vs SMA-7</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-teal-100">
                            {activeRollingGroup.methods.map((method) => (
                              <tr key={method.forecast_method}>
                                <td className="px-2 py-2 font-medium text-slate-800">{methodLabel(method.forecast_method)}</td>
                                <td className="px-2 py-2 tabular-nums">{formatNumber(method.metrics?.mae)}</td>
                                <td className="px-2 py-2 tabular-nums">{formatNumber(method.metrics?.rmse)}</td>
                                <td className="px-2 py-2 tabular-nums">{formatNumber(method.mae_difference_vs_sma7)}</td>
                                <td className="px-2 py-2 tabular-nums">{formatNumber(method.rmse_difference_vs_sma7)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </section>
                )}
                <details className="rounded-md border border-slate-200 p-3">
                  <summary className="cursor-pointer text-sm font-semibold text-[#102b3a]">Performance by medicine</summary>
                  <div className="mt-3 space-y-4">
                    {selectedRun.forecasting.by_medicine.map((group) => (
                      <div key={group.group_id} className="rounded-md border border-slate-100 p-3">
                        <h4 className="mb-2 text-sm font-semibold text-slate-800">{group.group_name} · {group.quantity_unit}</h4>
                        <MetricTable group={group} />
                      </div>
                    ))}
                  </div>
                </details>
                <details className="rounded-md border border-slate-200 p-3">
                  <summary className="cursor-pointer text-sm font-semibold text-[#102b3a]">Performance by facility and unit</summary>
                  <div className="mt-3 space-y-4">
                    {selectedRun.forecasting.by_facility_and_unit.map((group) => (
                      <div key={`${group.group_id}-${group.quantity_unit}`} className="rounded-md border border-slate-100 p-3">
                        <h4 className="mb-2 text-sm font-semibold text-slate-800">{group.group_name} · {group.quantity_unit}</h4>
                        <MetricTable group={group} />
                      </div>
                    ))}
                  </div>
                </details>
                <p className="rounded-md border border-slate-100 bg-slate-50 p-3 text-xs leading-5 text-slate-600">
                  MAE is the mean absolute error, RMSE is the square root of mean squared error, and WAPE is total absolute error divided by total actual demand. WAPE is undefined when test demand is zero. “Best” describes the lowest test MAE in this evaluated sample only; no significance test or generalization claim is made.
                </p>
              </div>
            )}
          </SectionCard>

          <SectionCard
            title="Redistribution benchmark"
            description="Existing Do Nothing, Greedy and Global MILP outputs are compared from the same initial persisted inventory and demand snapshot."
            actions={<span className="text-xs text-slate-500">Optimizer runtime {formatNumber(selectedRun.optimization.runtime_ms, 1)} ms</span>}
          >
            <div className="grid gap-5 lg:grid-cols-[minmax(0,1.15fr)_minmax(300px,0.85fr)]">
              <ComparisonTable
                headers={['Strategy', 'Solver status', 'Network service level', 'Transport cost', 'Facilities protected']}
                rows={selectedRun.optimization.strategies.map((strategy) => ({
                  key: strategy.strategy,
                  cells: [
                    <span className="font-semibold">{strategyLabel(strategy.strategy)}</span>,
                    <span className={`rounded-full px-2 py-1 text-xs font-semibold ${strategy.solver_status === 'optimal' ? 'bg-emerald-50 text-emerald-800' : 'bg-slate-100 text-slate-700'}`}>{strategy.solver_status}</span>,
                    formatPercent(strategy.network_service_level),
                    formatNumber(strategy.transportation_cost, 2),
                    formatNumber(strategy.facilities_protected, 0),
                  ],
                }))}
              />
              <div className="min-h-56 rounded-md border border-slate-100 bg-slate-50 p-3">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">Pair-mean network service level</h3>
                <p className="mt-1 text-[11px] text-slate-500">Dimensionless percentage; unlike medicine quantities are not pooled.</p>
                <div className="mt-3 h-48 min-w-0">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={serviceChartData} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="strategy" tick={{ fontSize: 10 }} />
                      <YAxis domain={[0, 100]} tick={{ fontSize: 10 }} unit="%" />
                      <Tooltip formatter={(value) => [`${formatNumber(Number(value), 2)}%`, 'Service level']} />
                      <Bar dataKey="serviceLevel" fill="#197c79" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>
            </div>
            <div className="mt-5">
              <h3 className="mb-2 text-sm font-semibold text-[#102b3a]">Demand, transfers and expiry-rescue proxy by medicine</h3>
              <ComparisonTable
                headers={['Medicine / unit', 'Unmet demand: Do Nothing', 'Unmet: Greedy', 'Unmet: Global MILP', 'Global vs Greedy', 'Transferred: Greedy', 'Transferred: MILP', 'MILP expiry-rescue proxy']}
                rows={selectedRun.optimization.by_medicine.map((item) => {
                  const greedyImprovement = item.unmet_demand_improvement_vs_greedy_percent.global_milp
                  return {
                    key: item.medicine_id,
                    cells: [
                      <span className="font-medium">{item.medicine_name}<span className="block text-xs text-slate-500">{item.quantity_unit}</span></span>,
                      formatQuantity(item.unmet_demand_by_strategy.do_nothing ?? 0, item.quantity_unit),
                      formatQuantity(item.unmet_demand_by_strategy.greedy ?? 0, item.quantity_unit),
                      formatQuantity(item.unmet_demand_by_strategy.global_milp ?? 0, item.quantity_unit),
                      greedyImprovement === null ? '— (greedy unmet = 0)' : `${formatNumber(greedyImprovement, 1)}%`,
                      formatQuantity(item.quantity_transferred_by_strategy.greedy ?? 0, item.quantity_unit),
                      formatQuantity(item.quantity_transferred_by_strategy.global_milp ?? 0, item.quantity_unit),
                      formatQuantity(item.expiry_rescue_quantity_by_strategy.global_milp ?? 0, item.quantity_unit),
                    ],
                  }
                })}
              />
            </div>
            <p className="mt-4 rounded-md border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-950">
              Expiry rescue is only the optimizer’s near-expiry allocation proxy; actual medicine wastage avoided is not measured. Percentage improvement uses Greedy unmet demand as denominator and is withheld when it is zero. Results are simulated, not real-world impact.
            </p>
            <details className="mt-3 rounded-md border border-slate-200 p-3">
              <summary className="cursor-pointer text-sm font-semibold text-[#102b3a]">Optimizer assumptions and limitations</summary>
              <ul className="mt-3 list-disc space-y-1 pl-5 text-xs leading-5 text-slate-600">
                {[...selectedRun.optimization.assumptions, ...selectedRun.optimization.limitations].map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
              </ul>
            </details>
          </SectionCard>

          <SectionCard
            title="Ablation study"
            description="Constraint-toggle experiments are only shown when the optimizer can implement them safely without changing production behavior."
          >
            <div className="space-y-3">
              {selectedRun.ablation.experiments.map((experiment) => (
                <article key={experiment.experiment_id} className="rounded-md border border-slate-200 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-semibold text-[#102b3a]">{experiment.label}</h3>
                    <span className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${experiment.status === 'measured' ? 'bg-teal-50 text-teal-800' : 'bg-amber-50 text-amber-900'}`}>
                      {experiment.status === 'measured' ? `Measured · ${experiment.solver_status}` : 'Counterfactual not run'}
                    </span>
                  </div>
                  <div className="mt-3 grid gap-3 text-xs md:grid-cols-2">
                    <div><p className="font-semibold text-slate-600">Constraints enabled</p><p className="mt-1 text-slate-700">{experiment.constraints_enabled.join(', ') || 'None specified'}</p></div>
                    <div><p className="font-semibold text-slate-600">Constraints disabled</p><p className="mt-1 text-slate-700">{experiment.constraints_disabled.join(', ') || 'None'}</p></div>
                  </div>
                  <p className="mt-3 text-xs leading-5 text-slate-600">{experiment.explanation}</p>
                  {experiment.status === 'measured' && (
                    <p className="mt-2 text-xs text-teal-800">
                      The measured full-optimizer values are detailed in the redistribution table above; no counterfactual values are inferred.
                    </p>
                  )}
                </article>
              ))}
            </div>
            <p className="mt-4 rounded-md border border-slate-100 bg-slate-50 p-3 text-xs leading-5 text-slate-600">
              The current production optimizer encodes expiry eligibility during candidate generation and encodes donor and route limits in variable bounds/constraints. It does not expose a safe experiment configuration. Relaxed results are therefore unsupported, not zero-effect.
            </p>
          </SectionCard>

          <SectionCard
            title="Crisis resilience benchmark"
            description="Each selected scenario reuses CrisisLab’s reproducible request and compares three strategies under one disrupted snapshot."
          >
            {selectedRun.crisis.scenarios.length === 0 ? (
              <EmptyState title="No scenario records" description="No supported CrisisLab benchmark configuration was returned." />
            ) : (
              <div className="space-y-5">
                <label className="block max-w-lg text-xs font-medium text-slate-600">
                  Scenario
                  <select
                    value={activeScenario?.scenario_id ?? ''}
                    onChange={(event) => setSelectedScenarioId(event.target.value)}
                    className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
                  >
                    {selectedRun.crisis.scenarios.map((scenario) => (
                      <option key={scenario.scenario_id} value={scenario.scenario_id}>
                        {scenario.label} · {scenario.status}
                      </option>
                    ))}
                  </select>
                </label>
                {activeScenario && (
                  activeScenario.status === 'completed' ? (
                    <>
                      <div className="grid gap-3 sm:grid-cols-3">
                        <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
                          <p className="text-[11px] font-semibold uppercase text-slate-500">Before disruption</p>
                          <p className="mt-1 text-lg font-semibold text-[#102b3a]">{formatPercent(activeScenario.baseline_service_level)}</p>
                        </div>
                        <div className="rounded-md border border-amber-100 bg-amber-50 p-3">
                          <p className="text-[11px] font-semibold uppercase text-amber-800">Disrupted · before redistribution</p>
                          <p className="mt-1 text-lg font-semibold text-[#102b3a]">{formatPercent(activeScenario.disrupted_service_level)}</p>
                        </div>
                        <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
                          <p className="text-[11px] font-semibold uppercase text-slate-500">Solver status</p>
                          <p className="mt-1 text-lg font-semibold text-[#102b3a]">{activeScenario.solver_status}</p>
                        </div>
                      </div>
                      <div className="grid gap-5 lg:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
                        <div className="min-h-56 rounded-md border border-slate-100 bg-slate-50 p-3">
                          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">Strategy service levels</h3>
                          <div className="mt-3 h-48 min-w-0">
                            <ResponsiveContainer width="100%" height="100%">
                              <BarChart data={scenarioChartData} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                                <XAxis dataKey="strategy" tick={{ fontSize: 10 }} />
                                <YAxis domain={[0, 100]} tick={{ fontSize: 10 }} unit="%" />
                                <Tooltip formatter={(value) => [`${formatNumber(Number(value), 2)}%`, 'Service level']} />
                                <Bar dataKey="serviceLevel" fill="#507895" radius={[4, 4, 0, 0]} />
                              </BarChart>
                            </ResponsiveContainer>
                          </div>
                        </div>
                        <ComparisonTable
                          headers={['Strategy', 'Status', 'Service level', 'Transport cost', 'Facilities protected']}
                          rows={activeScenario.strategies.map((strategy) => ({
                            key: strategy.strategy,
                            cells: [
                              <span className="font-semibold">{strategyLabel(strategy.strategy)}</span>,
                              strategy.solver_status,
                              formatPercent(strategy.network_service_level),
                              formatNumber(strategy.transportation_cost, 2),
                              formatNumber(strategy.facilities_protected, 0),
                            ],
                          }))}
                        />
                      </div>
                      <details className="rounded-md border border-slate-200 p-3">
                        <summary className="cursor-pointer text-sm font-semibold text-[#102b3a]">Per-medicine unmet demand and transfer quantities</summary>
                        <div className="mt-3 space-y-4">
                          {activeScenario.strategies.map((strategy) => (
                            <div key={strategy.strategy}>
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">{strategyLabel(strategy.strategy)}</h4>
                              <ComparisonTable
                                headers={['Medicine / unit', 'Unmet demand', 'Transfer quantity']}
                                rows={selectedRun.optimization.by_medicine.map((medicine) => {
                                  const unit = strategy.quantity_units_by_medicine[medicine.medicine_id] ?? medicine.quantity_unit
                                  return {
                                    key: medicine.medicine_id,
                                    cells: [
                                      <span className="font-medium">{medicine.medicine_name}<span className="block text-xs text-slate-500">{unit}</span></span>,
                                      formatQuantity(strategy.unmet_demand_by_medicine[medicine.medicine_id] ?? 0, unit),
                                      formatQuantity(strategy.quantity_transferred_by_medicine[medicine.medicine_id] ?? 0, unit),
                                    ],
                                  }
                                })}
                              />
                            </div>
                          ))}
                        </div>
                      </details>
                      <details className="rounded-md border border-slate-200 p-3">
                        <summary className="cursor-pointer text-sm font-semibold text-[#102b3a]">Exact reproducible scenario configuration</summary>
                        <pre className="mt-3 overflow-x-auto rounded-md bg-slate-950 p-3 text-xs leading-5 text-slate-100">{JSON.stringify(activeScenario.configuration, null, 2)}</pre>
                        {activeScenario.crisis_lab_run_id && <p className="mt-2 break-all text-xs text-slate-500">CrisisLab run: {activeScenario.crisis_lab_run_id}</p>}
                      </details>
                      <ul className="list-disc space-y-1 pl-5 text-xs leading-5 text-slate-500">
                        {activeScenario.limitations.map((limitation) => <li key={limitation}>{limitation}</li>)}
                      </ul>
                    </>
                  ) : (
                    <div className="rounded-md border border-amber-200 bg-amber-50 p-4 text-sm text-amber-950">
                      <p className="font-semibold">Scenario {activeScenario.status}</p>
                      <p className="mt-1">{activeScenario.error ?? 'No additional scenario details were returned.'}</p>
                      {activeScenario.status === 'failed' && <p className="mt-2 text-xs">The failed scenario is retained in this evaluation; no outcome is inferred.</p>}
                    </div>
                  )
                )}
                <p className="text-xs leading-5 text-slate-500">
                  Service-level outcomes are simulation estimates, not a time-to-recovery measure. CrisisLab does not simulate a daily recovery trajectory. The exact input configuration and solver status are retained per scenario.
                </p>
              </div>
            )}
          </SectionCard>

          <div className="flex flex-wrap items-center gap-2 rounded-md border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500">
            <Clock3 size={14} />
            <span>Executed {formatTimestamp(selectedRun.executed_at)}</span>
            <span>·</span>
            <span>Algorithm {selectedRun.configuration.algorithm_identifier}</span>
            <span>·</span>
            <span className="break-all">Run {selectedRun.run_id}</span>
          </div>
        </>
      )}

      {datasetId && !loadingHistory && !selectedRun && !historyError && (
        <SectionCard title="Start a reproducible experiment" description="No prior evaluation result exists for this dataset.">
          <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="max-w-3xl text-sm leading-6 text-slate-600">
              The run evaluates all eligible facility-medicine demand series, compares existing redistribution strategies,
              records constraint ablation limitations, and executes supported CrisisLab scenarios.
            </p>
            <button
              type="button"
              onClick={() => void runSuite()}
              disabled={running}
              className="inline-flex shrink-0 items-center gap-2 rounded-md bg-[#176a66] px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60"
            >
              <Play size={15} /> {running ? 'Running suite…' : 'Run first evaluation'}
            </button>
          </div>
        </SectionCard>
      )}

      {running && (
        <p role="status" className="rounded-md border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
          Running deterministic forecasting, optimization and CrisisLab experiments. This may take a short while.
        </p>
      )}

      {!selectedRun && runError && (
        <div className="rounded-md border border-slate-200 bg-white p-4 text-xs text-slate-500">
          <span className="inline-flex items-center gap-2"><CircleAlert size={14} /> No result was added to history unless the backend confirms a saved run.</span>
        </div>
      )}
    </div>
  )
}
