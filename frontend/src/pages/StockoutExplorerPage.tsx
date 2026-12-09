import { useMemo, useState } from 'react'
import { AlertTriangle, Activity, RefreshCw, ShieldCheck, TrendingDown } from 'lucide-react'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { SortableTable, type SortableColumn } from '../components/SortableTable'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'
import { useApiCollection } from '../hooks/useApiCollection'
import type { RiskLevel, RiskRecord, StockoutRiskResponse } from '../types/api'

const riskLevels: RiskLevel[] = ['critical', 'high', 'medium', 'low', 'insufficient_data']
const riskRank: Record<RiskLevel, number> = {
  critical: 0,
  high: 1,
  medium: 2,
  low: 3,
  insufficient_data: 4,
}

function formatDate(value: string | null) {
  if (!value) return 'Not projected'
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatQuantity(value: number | null | undefined, unit: string, digits = 1) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)} ${unit}`
}

function RiskBadge({ level, label }: { level: RiskLevel; label?: string }) {
  if (level === 'insufficient_data') {
    return <span className="inline-flex whitespace-nowrap rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600">{label ?? 'Insufficient data'}</span>
  }
  return <StatusBadge status={level} label={label ?? level} />
}

function DetailMetric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

export function StockoutExplorerPage() {
  const { data, loading, refreshing, error, refresh } =
    useApiCollection<StockoutRiskResponse>('/api/v1/stockout-risks')
  const [facilitySearch, setFacilitySearch] = useState('')
  const [medicineSearch, setMedicineSearch] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('all')
  const [medicineFilter, setMedicineFilter] = useState('all')
  const [riskFilter, setRiskFilter] = useState<'all' | RiskLevel>('all')
  const [selected, setSelected] = useState<RiskRecord | null>(null)

  const risks = data?.risks ?? []
  const facilities = useMemo(
    () =>
      [...new Map(risks.map((risk) => [risk.facility_id, risk.facility_name])).entries()]
        .map(([id, name]) => ({ id, name }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [risks],
  )
  const medicines = useMemo(
    () =>
      [...new Map(risks.map((risk) => [risk.medicine_id, risk.medicine_name])).entries()]
        .map(([id, name]) => ({ id, name }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [risks],
  )
  const filteredRisks = risks.filter((risk) => (
    risk.facility_name.toLocaleLowerCase().includes(facilitySearch.trim().toLocaleLowerCase()) &&
    risk.medicine_name.toLocaleLowerCase().includes(medicineSearch.trim().toLocaleLowerCase()) &&
    (facilityFilter === 'all' || risk.facility_id === facilityFilter) &&
    (medicineFilter === 'all' || risk.medicine_id === medicineFilter) &&
    (riskFilter === 'all' || risk.risk_level === riskFilter)
  ))

  const riskCounts = {
    critical: risks.filter((risk) => risk.risk_level === 'critical').length,
    high: risks.filter((risk) => risk.risk_level === 'high').length,
    medium: risks.filter((risk) => risk.risk_level === 'medium').length,
    low: risks.filter((risk) => risk.risk_level === 'low').length,
  }
  const insufficientCount = risks.filter((risk) => risk.risk_level === 'insufficient_data').length

  const columns: SortableColumn<RiskRecord>[] = [
    {
      id: 'facility_medicine',
      header: 'Facility / medicine',
      sortValue: (row) => `${row.facility_name} ${row.medicine_name}`,
      render: (row) => (
        <div>
          <p className="font-semibold text-slate-800">{row.facility_name}</p>
          <p className="mt-1 text-xs text-slate-500">{row.medicine_name}</p>
        </div>
      ),
    },
    {
      id: 'risk',
      header: 'Current risk',
      sortValue: (row) => riskRank[row.risk_level],
      render: (row) => <RiskBadge level={row.risk_level} />,
    },
    {
      id: 'projected_risk',
      header: 'After confirmed inbound',
      sortValue: (row) => riskRank[row.projected_risk_level_after_confirmed_inbound],
      render: (row) => <RiskBadge level={row.projected_risk_level_after_confirmed_inbound} />,
    },
    {
      id: 'days',
      header: 'Days of stock',
      sortValue: (row) => row.estimated_days_of_stock,
      render: (row) => row.estimated_days_of_stock === null ? '—' : `${row.estimated_days_of_stock.toFixed(1)} days`,
    },
    {
      id: 'stockout_date',
      header: 'Current stockout date',
      sortValue: (row) => row.estimated_stockout_date,
      render: (row) => <span className="whitespace-nowrap">{formatDate(row.estimated_stockout_date)}</span>,
    },
    {
      id: 'projected_date',
      header: 'After inbound date',
      sortValue: (row) => row.projected_stockout_date_after_confirmed_inbound,
      render: (row) => <span className="whitespace-nowrap">{formatDate(row.projected_stockout_date_after_confirmed_inbound)}</span>,
    },
    {
      id: 'daily_demand',
      header: 'Predicted avg/day',
      sortValue: (row) => row.average_predicted_daily_demand,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.average_predicted_daily_demand, `${row.quantity_unit}/day`)}</span>,
    },
    {
      id: 'demand_14d',
      header: 'Demand · 14d',
      sortValue: (row) => row.predicted_demand_next_14_days,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.predicted_demand_next_14_days, row.quantity_unit)}</span>,
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Stockout Intelligence Explorer"
        description="Review current facility–medicine shortage risk, forecast evidence, and the projected view after confirmed inbound orders."
        actions={
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={refreshing}
            className="inline-flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
            Refresh
          </button>
        }
      />

      {data && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600">
          <span className="font-medium text-slate-700">Dataset: {data.dataset_id}</span>
          <span className={`rounded-full px-2 py-1 font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
            {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
          </span>
          <span>As of {formatDate(data.as_of_date)}</span>
          <span>Risk and stockout dates are backend projections, not observed outcomes.</span>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      {error && (
        <div className="space-y-3">
          <ErrorState title="Stockout risks could not be loaded" message={error.message} />
          <button type="button" onClick={() => void refresh()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Critical risk" value={riskCounts.critical} detail="Current backend classification" icon={AlertTriangle} tone="rose" />
            <StatCard label="High risk" value={riskCounts.high} detail="Current backend classification" icon={TrendingDown} tone="amber" />
            <StatCard label="Medium risk" value={riskCounts.medium} detail="Current backend classification" icon={Activity} tone="teal" />
            <StatCard label="Low risk" value={riskCounts.low} detail="Current backend classification" icon={ShieldCheck} tone="navy" />
          </div>
          {insufficientCount > 0 && (
            <p className="text-xs text-slate-500">
              {insufficientCount} additional records are classified as insufficient data; use the risk filter to inspect them.
            </p>
          )}

          <SectionCard
            title="Find stockout risks"
            description="Filters and search run against the loaded risk records. No backend state is modified."
          >
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              <label className="text-xs font-medium text-slate-600">
                Search facility
                <input type="search" value={facilitySearch} onChange={(event) => setFacilitySearch(event.target.value)} placeholder="Facility name" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Search medicine
                <input type="search" value={medicineSearch} onChange={(event) => setMedicineSearch(event.target.value)} placeholder="Medicine name" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Facility
                <select value={facilityFilter} onChange={(event) => setFacilityFilter(event.target.value)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All facilities</option>
                  {facilities.map((facility) => <option key={facility.id} value={facility.id}>{facility.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Medicine
                <select value={medicineFilter} onChange={(event) => setMedicineFilter(event.target.value)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All medicines</option>
                  {medicines.map((medicine) => <option key={medicine.id} value={medicine.id}>{medicine.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Risk level
                <select value={riskFilter} onChange={(event) => setRiskFilter(event.target.value as 'all' | RiskLevel)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All risk levels</option>
                  {riskLevels.map((level) => <option key={level} value={level}>{level.replaceAll('_', ' ')}</option>)}
                </select>
              </label>
            </div>
          </SectionCard>

          {error && <ErrorState title="Refresh failed; showing the last loaded data" message={error.message} />}

          <SectionCard
            title="Facility–medicine stockout risks"
            description="Sort by risk level, days of stock, or projected date. Select a row for returned explanation and forecast evidence."
            actions={<span className="text-xs text-slate-500">{filteredRisks.length} of {risks.length} records</span>}
          >
            {filteredRisks.length === 0 ? (
              <EmptyState title="No stockout risks match" description="Change or clear the search and filters to view matching records." />
            ) : (
              <SortableTable
                columns={columns}
                rows={filteredRisks}
                rowKey={(row) => `${row.facility_id}-${row.medicine_id}`}
                rowLabel={(row) => `Open ${row.risk_level.replaceAll('_', ' ')} risk details for ${row.medicine_name} at ${row.facility_name}`}
                initialSort={{ id: 'risk', direction: 'asc' }}
                onRowSelect={setSelected}
              />
            )}
          </SectionCard>
        </>
      )}

      {data && selected && (
        <RecordDetailPanel
          title={selected.medicine_name}
          subtitle={`${selected.facility_name} · ${selected.quantity_unit} · ${data.dataset_id}`}
          onClose={() => setSelected(null)}
        >
          <div className="mb-5 flex flex-wrap items-center gap-2">
            <RiskBadge level={selected.risk_level} label={`Current: ${selected.risk_level.replaceAll('_', ' ')}`} />
            <RiskBadge level={selected.projected_risk_level_after_confirmed_inbound} label={`After inbound: ${selected.projected_risk_level_after_confirmed_inbound.replaceAll('_', ' ')}`} />
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
            </span>
          </div>

          <section aria-labelledby="risk-explanation-heading">
            <h3 id="risk-explanation-heading" className="text-sm font-semibold text-[#102b3a]">Backend risk explanation</h3>
            <p className="mt-2 rounded-md border border-slate-200 bg-slate-50 p-4 text-sm leading-6 text-slate-700">{selected.risk_explanation || 'No explanation was returned for this record.'}</p>
          </section>

          <section className="mt-6" aria-labelledby="risk-position-heading">
            <h3 id="risk-position-heading" className="mb-3 text-sm font-semibold text-[#102b3a]">Inventory and stockout projection</h3>
            <dl className="grid gap-2 sm:grid-cols-2">
              <DetailMetric label="Usable stock" value={formatQuantity(selected.usable_stock, selected.quantity_unit)} />
              <DetailMetric label="Estimated days of stock" value={selected.estimated_days_of_stock === null ? 'Not available' : `${selected.estimated_days_of_stock.toFixed(2)} days`} />
              <DetailMetric label="Current stockout date" value={formatDate(selected.estimated_stockout_date)} />
              <DetailMetric label="After confirmed inbound date" value={formatDate(selected.projected_stockout_date_after_confirmed_inbound)} />
              <DetailMetric label="Projected unmet demand · forecast horizon" value={formatQuantity(selected.projected_unmet_demand_after_confirmed_inbound, selected.quantity_unit)} />
              <DetailMetric label="Current unmet demand · forecast horizon" value={formatQuantity(selected.expected_unmet_demand_over_forecast_horizon, selected.quantity_unit)} />
              <DetailMetric label="Forecast horizon" value={`${selected.forecast_horizon_days} days`} />
              <DetailMetric label="Demand sufficiency" value={`${selected.data_sufficiency_status} · ${selected.contributing_factors.historical_observations} observations`} />
            </dl>
          </section>

          <section className="mt-6" aria-labelledby="forecast-evidence-heading">
            <h3 id="forecast-evidence-heading" className="mb-3 text-sm font-semibold text-[#102b3a]">Forecast evidence</h3>
            <dl className="grid gap-2 sm:grid-cols-2">
              <DetailMetric label="Forecast method" value={selected.forecast_method ?? 'Not reported'} />
              <DetailMetric label="Average predicted demand / day" value={`${formatQuantity(selected.average_predicted_daily_demand, selected.quantity_unit)}/day`} />
              <DetailMetric label="Predicted demand · 7 days" value={formatQuantity(selected.predicted_demand_next_7_days, selected.quantity_unit)} />
              <DetailMetric label="Predicted demand · 14 days" value={formatQuantity(selected.predicted_demand_next_14_days, selected.quantity_unit)} />
              <DetailMetric label="Demand safeguard applied" value={selected.recent_demand_safeguard_applied ? 'Yes' : 'No'} />
              <DetailMetric label="Recent demand trend" value={`${selected.contributing_factors.recent_consumption_trend}${selected.contributing_factors.recent_consumption_trend_change_percent === null ? '' : ` · ${selected.contributing_factors.recent_consumption_trend_change_percent.toFixed(1)}%`}`} />
              <DetailMetric label="Confirmed inbound" value={formatQuantity(selected.confirmed_inbound_quantity, selected.quantity_unit)} />
              <DetailMetric label="Inbound within 7 days" value={formatQuantity(selected.incoming_quantity_within_7_days, selected.quantity_unit)} />
              <DetailMetric label="Inbound within 14 days" value={formatQuantity(selected.incoming_quantity_within_14_days, selected.quantity_unit)} />
              <DetailMetric label="Overdue open orders" value={formatQuantity(selected.overdue_open_order_quantity, selected.quantity_unit)} />
              <DetailMetric label="Unexpired on-hand inventory" value={formatQuantity(selected.contributing_factors.unexpired_on_hand_inventory, selected.quantity_unit)} />
              <DetailMetric label="Reserved inventory excluded" value={formatQuantity(selected.contributing_factors.reserved_inventory_excluded, selected.quantity_unit)} />
              <DetailMetric label="Expired inventory excluded" value={formatQuantity(selected.contributing_factors.expired_inventory_excluded, selected.quantity_unit)} />
            </dl>
            {selected.evaluation_metrics && (
              <div className="mt-4 rounded-md border border-slate-200 p-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Forecast evaluation metrics</p>
                <dl className="mt-3 grid gap-2 sm:grid-cols-3">
                  <DetailMetric label="MAE" value={formatQuantity(selected.evaluation_metrics.mae, selected.quantity_unit)} />
                  <DetailMetric label="RMSE" value={formatQuantity(selected.evaluation_metrics.rmse, selected.quantity_unit)} />
                  <DetailMetric label="WAPE" value={selected.evaluation_metrics.wape_defined && selected.evaluation_metrics.wape !== null ? `${(selected.evaluation_metrics.wape * 100).toFixed(1)}%` : 'Undefined'} />
                </dl>
              </div>
            )}
          </section>

          <section className="mt-6 rounded-md border border-teal-100 bg-teal-50/60 p-4" aria-labelledby="risk-rules-heading">
            <h3 id="risk-rules-heading" className="text-sm font-semibold text-[#145e5b]">Documented backend risk rules</h3>
            <p className="mt-2 text-xs leading-5 text-slate-600">
              Default methodology: zero usable stock or at most 2 days is critical; over 2 through 5 days is high; over 5 through 10 days is medium; over 10 days or zero modeled demand with positive usable stock is low. Fewer than 28 demand observations with positive stock is classified as insufficient data; zero usable stock remains critical. These thresholds can be configured by the backend; the frontend displays, but does not recalculate, the returned classification.
            </p>
          </section>

          {selected.limitations.length > 0 && (
            <section className="mt-6" aria-labelledby="risk-limitations-heading">
              <h3 id="risk-limitations-heading" className="mb-2 text-sm font-semibold text-[#102b3a]">Forecast limitations</h3>
              <ul className="list-disc space-y-1 pl-5 text-xs leading-5 text-slate-600">
                {selected.limitations.map((limitation, index) => <li key={`${index}-${limitation}`}>{limitation}</li>)}
              </ul>
            </section>
          )}
        </RecordDetailPanel>
      )}
    </div>
  )
}
