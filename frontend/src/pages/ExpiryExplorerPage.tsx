import { useState } from 'react'
import { CalendarClock, CalendarDays, PackageSearch, RefreshCw, ShieldAlert } from 'lucide-react'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { SortableTable, type SortableColumn } from '../components/SortableTable'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'
import { useApiCollection } from '../hooks/useApiCollection'
import type { ExpiryBatch, ExpiryIntelligenceResponse, ExpiryStatus } from '../types/api'

type ExpiryWindow = 'all' | 'expired' | '7' | '30' | '60'

const expiryStatuses: ExpiryStatus[] = [
  'expired',
  'within_7_days',
  'within_30_days',
  'within_60_days',
  'healthy',
]

function formatDate(value: string) {
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatQuantity(value: number | null | undefined, unit: string, digits = 1) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)} ${unit}`
}

function expiryBadge(batch: ExpiryBatch) {
  if (batch.status === 'expired') return <StatusBadge status="critical" label="Expired · not usable" />
  if (batch.days_until_expiry <= 7) return <StatusBadge status="high" label="Urgent · within 7 days" />
  if (batch.days_until_expiry <= 30) return <StatusBadge status="medium" label="Within 30 days" />
  if (batch.days_until_expiry <= 60) return <StatusBadge status="low" label="Within 60 days" />
  return <StatusBadge status="low" label="Healthy" />
}

function DetailMetric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

function withinDays(batch: ExpiryBatch, days: number) {
  return batch.status !== 'expired' && batch.days_until_expiry >= 0 && batch.days_until_expiry <= days
}

export function ExpiryExplorerPage() {
  const { data, loading, refreshing, error, refresh } =
    useApiCollection<ExpiryIntelligenceResponse>('/api/v1/expiry-intelligence')
  const [facilitySearch, setFacilitySearch] = useState('')
  const [medicineSearch, setMedicineSearch] = useState('')
  const [batchSearch, setBatchSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | ExpiryStatus>('all')
  const [windowFilter, setWindowFilter] = useState<ExpiryWindow>('all')
  const [selected, setSelected] = useState<ExpiryBatch | null>(null)

  const batches = data?.batches ?? []
  const filteredBatches = batches.filter((batch) => {
    const facilityQuery = facilitySearch.trim().toLocaleLowerCase()
    const medicineQuery = medicineSearch.trim().toLocaleLowerCase()
    const batchQuery = batchSearch.trim().toLocaleLowerCase()
    const matchesWindow =
      windowFilter === 'all' ||
      (windowFilter === 'expired' && batch.status === 'expired') ||
      (windowFilter !== 'expired' &&
        withinDays(batch, Number(windowFilter)))
    return (
      batch.facility_name.toLocaleLowerCase().includes(facilityQuery) &&
      batch.medicine_name.toLocaleLowerCase().includes(medicineQuery) &&
      `${batch.batch_id} ${batch.batch_code}`.toLocaleLowerCase().includes(batchQuery) &&
      (statusFilter === 'all' || batch.status === statusFilter) &&
      matchesWindow
    )
  })

  const expiredCount = batches.filter((batch) => batch.status === 'expired').length
  const expiring7Count = batches.filter((batch) => withinDays(batch, 7)).length
  const expiring30Count = batches.filter((batch) => withinDays(batch, 30)).length
  const expiring60Count = batches.filter((batch) => withinDays(batch, 60)).length

  const columns: SortableColumn<ExpiryBatch>[] = [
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
      id: 'batch',
      header: 'Batch',
      sortValue: (row) => row.batch_code,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800">{row.batch_code}</p>
          <p className="mt-1 font-mono text-[10px] text-slate-400">{row.batch_id}</p>
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Expiry status',
      sortValue: (row) => row.days_until_expiry,
      render: (row) => expiryBadge(row),
    },
    {
      id: 'quantity_on_hand',
      header: 'Physical on-hand',
      sortValue: (row) => row.quantity_on_hand,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.quantity_on_hand, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'unreserved_quantity',
      header: 'Unreserved balance',
      sortValue: (row) => row.unreserved_quantity,
      render: (row) => (
        <span className={`whitespace-nowrap font-medium ${row.status === 'expired' ? 'text-rose-700' : 'text-slate-700'}`}>
          {formatQuantity(row.unreserved_quantity, row.quantity_unit, 0)}
          {row.status === 'expired' && <span className="ml-1 text-[10px] font-semibold">(not usable)</span>}
        </span>
      ),
    },
    {
      id: 'at_risk',
      header: 'Quantity at risk',
      sortValue: (row) => row.quantity_at_risk,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.quantity_at_risk, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'expiry_date',
      header: 'Expiry date',
      sortValue: (row) => row.expires_on,
      render: (row) => <span className="whitespace-nowrap">{formatDate(row.expires_on)}</span>,
    },
    {
      id: 'days_remaining',
      header: 'Days remaining',
      sortValue: (row) => row.days_until_expiry,
      render: (row) => (
        <span className={`whitespace-nowrap font-semibold ${row.status === 'expired' ? 'text-rose-700' : row.days_until_expiry <= 7 ? 'text-orange-700' : 'text-slate-700'}`}>
          {row.status === 'expired' ? `${Math.abs(row.days_until_expiry)} days past expiry` : `${row.days_until_expiry} days`}
        </span>
      ),
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Expiry Intelligence"
        description="Monitor medicine batches by expiry date, distinguish expired balances from stock still within its usable period, and review quantities reported at risk."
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
          <span>Expiry date is the last day a batch is considered usable by the dataset rules.</span>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      {error && (
        <div className="space-y-3">
          <ErrorState title="Expiry intelligence could not be loaded" message={error.message} />
          <button type="button" onClick={() => void refresh()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Expired batches" value={expiredCount} detail="Backend status: expired" icon={ShieldAlert} tone="rose" />
            <StatCard label="Expiring within 7 days" value={expiring7Count} detail="Non-expired batches, inclusive window" icon={CalendarClock} tone="amber" />
            <StatCard label="Expiring within 30 days" value={expiring30Count} detail="Includes batches expiring within 7 days" icon={CalendarDays} tone="amber" />
            <StatCard label="Expiring within 60 days" value={expiring60Count} detail="Includes batches expiring within 7 and 30 days" icon={PackageSearch} tone="teal" />
          </div>

          <SectionCard
            title="Find batches"
            description="Search by facility, medicine, batch code or batch ID. Time-window counts are batch counts; quantities remain unit-specific."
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
                Search batch
                <input type="search" value={batchSearch} onChange={(event) => setBatchSearch(event.target.value)} placeholder="Batch code or ID" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Expiry status
                <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as 'all' | ExpiryStatus)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All statuses</option>
                  {expiryStatuses.map((status) => <option key={status} value={status}>{status.replaceAll('_', ' ')}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Time window
                <select value={windowFilter} onChange={(event) => setWindowFilter(event.target.value as ExpiryWindow)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All time windows</option>
                  <option value="expired">Past expiry</option>
                  <option value="7">Expiring within 7 days</option>
                  <option value="30">Expiring within 30 days</option>
                  <option value="60">Expiring within 60 days</option>
                </select>
              </label>
            </div>
          </SectionCard>

          {error && <ErrorState title="Refresh failed; showing the last loaded data" message={error.message} />}

          <SectionCard
            title="Batch expiry records"
            description="Unreserved balances are shown as reported. Expired stock is marked not usable even if an unreserved balance is present."
            actions={<span className="text-xs text-slate-500">{filteredBatches.length} of {batches.length} batches</span>}
          >
            {filteredBatches.length === 0 ? (
              <EmptyState title="No batches match" description="Change or clear the search, status, or time-window filters to see matching batches." />
            ) : (
              <SortableTable
                columns={columns}
                rows={filteredBatches}
                rowKey={(row) => row.batch_id}
                rowLabel={(row) => `Open ${row.status.replaceAll('_', ' ')} batch ${row.batch_code} for ${row.medicine_name} at ${row.facility_name}`}
                initialSort={{ id: 'days_remaining', direction: 'asc' }}
                onRowSelect={setSelected}
                pageSize={50}
              />
            )}
          </SectionCard>
        </>
      )}

      {data && selected && (
        <RecordDetailPanel
          title={selected.batch_code}
          subtitle={`${selected.medicine_name} · ${selected.facility_name} · ${selected.quantity_unit}`}
          onClose={() => setSelected(null)}
        >
          <div className="mb-5 flex flex-wrap items-center gap-2">
            {expiryBadge(selected)}
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
            </span>
            <span className="text-xs text-slate-500">As of {formatDate(data.as_of_date)}</span>
          </div>

          <p className="mb-5 break-all font-mono text-xs text-slate-500">Batch ID: {selected.batch_id}</p>
          <dl className="grid gap-2 sm:grid-cols-2">
            <DetailMetric label="Facility" value={selected.facility_name} />
            <DetailMetric label="Medicine" value={selected.medicine_name} />
            <DetailMetric label="Quantity unit" value={selected.quantity_unit} />
            <DetailMetric label="Backend expiry status" value={selected.status.replaceAll('_', ' ')} />
            <DetailMetric label="Expiry date" value={formatDate(selected.expires_on)} />
            <DetailMetric label="Days until expiry" value={selected.days_until_expiry < 0 ? `${Math.abs(selected.days_until_expiry)} days past expiry` : `${selected.days_until_expiry} days`} />
            <DetailMetric label="Physical on-hand" value={formatQuantity(selected.quantity_on_hand, selected.quantity_unit, 0)} />
            <DetailMetric label="Reserved quantity" value={formatQuantity(selected.quantity_reserved, selected.quantity_unit, 0)} />
            <DetailMetric label="Unreserved balance" value={`${formatQuantity(selected.unreserved_quantity, selected.quantity_unit, 0)}${selected.status === 'expired' ? ' · not usable' : ' · within usable period'}`} />
            <DetailMetric label="Quantity at risk" value={formatQuantity(selected.quantity_at_risk, selected.quantity_unit, 0)} />
            <DetailMetric label="Estimated wastage" value={formatQuantity(selected.estimated_wastage_quantity, selected.quantity_unit)} />
          </dl>
          <p className="mt-5 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs leading-5 text-slate-600">
            Estimated wastage is the backend's demand-based estimate for this batch, not a confirmed loss or guaranteed saving. The backend treats the expiry date as the last usable day.
          </p>
        </RecordDetailPanel>
      )}
    </div>
  )
}
