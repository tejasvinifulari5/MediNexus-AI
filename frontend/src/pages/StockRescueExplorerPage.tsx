import { useCallback, useMemo, useState } from 'react'
import { ArrowDownLeft, ArrowUpRight, CalendarClock, CircleAlert, RefreshCw, ShieldCheck, Truck } from 'lucide-react'
import { apiClient } from '../lib/api'
import { useApiRequest } from '../hooks/useApiCollection'
import type {
  ExpiryBatch,
  ExpiryIntelligenceResponse,
  TransferEdge,
  TransferEligibilityResponse,
} from '../types/api'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { SortableTable, type SortableColumn } from '../components/SortableTable'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'

interface TransferExplorerData {
  eligibility: TransferEligibilityResponse
  expiry: ExpiryIntelligenceResponse | null
  expiryError: string | null
}

function errorMessage(reason: unknown) {
  if (reason instanceof Error) return reason.message
  if (typeof reason === 'object' && reason !== null && 'message' in reason && typeof reason.message === 'string') {
    return reason.message
  }
  return 'Batch expiry details could not be loaded.'
}

function formatDate(value: string | null) {
  if (!value) return 'Not available'
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatQuantity(value: number | null | undefined, unit: string, digits = 1) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)} ${unit}`
}

function EdgeEligibilityBadge({ eligible }: { eligible: boolean }) {
  return eligible
    ? <StatusBadge status="connected" label="Eligible candidate" />
    : <StatusBadge status="unavailable" label="Not eligible" />
}

function RouteBadge({ available }: { available: boolean }) {
  return available
    ? <StatusBadge status="low" label="Route available" />
    : <StatusBadge status="critical" label="Route unavailable" />
}

function ExpiryBadge({ edge, batchListAvailable, batchRecords }: {
  edge: TransferEdge
  batchListAvailable: boolean
  batchRecords: ExpiryBatch[]
}) {
  if (!edge.batch_expiry_eligible) {
    return <StatusBadge status="critical" label="No arrival-valid batch" />
  }
  if (!batchListAvailable) {
    return <span className="inline-flex whitespace-nowrap rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600">Expiry date unavailable</span>
  }
  if (batchRecords.length === 0) {
    return <span className="inline-flex whitespace-nowrap rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600">Batch details unavailable</span>
  }
  const soon = batchRecords.some((batch) => batch.status === 'within_7_days' || batch.status === 'within_30_days')
  return soon
    ? <StatusBadge status="high" label="Eligible batch expires within 30d" />
    : <StatusBadge status="low" label="Valid through arrival" />
}

function DetailMetric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

export function StockRescueExplorerPage() {
  const request = useCallback(async (): Promise<TransferExplorerData> => {
    const eligibilityResponse = await apiClient.get<TransferEligibilityResponse>('/api/v1/transfers/eligibility')
    let expiry: ExpiryIntelligenceResponse | null = null
    let expiryError: string | null = null
    try {
      const expiryResponse = await apiClient.get<ExpiryIntelligenceResponse>('/api/v1/expiry-intelligence', {
        params: { dataset_id: eligibilityResponse.data.dataset_id },
      })
      if (expiryResponse.data.dataset_id !== eligibilityResponse.data.dataset_id) {
        throw new Error('Expiry batch data belongs to a different dataset; batch dates are withheld.')
      }
      expiry = expiryResponse.data
    } catch (reason) {
      expiryError = errorMessage(reason)
    }
    return { eligibility: eligibilityResponse.data, expiry, expiryError }
  }, [])
  const { data, loading, refreshing, error, refresh } = useApiRequest(request)
  const [facilitySearch, setFacilitySearch] = useState('')
  const [medicineSearch, setMedicineSearch] = useState('')
  const [batchRouteSearch, setBatchRouteSearch] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('all')
  const [medicineFilter, setMedicineFilter] = useState('all')
  const [eligibilityFilter, setEligibilityFilter] = useState<'all' | 'eligible' | 'rejected'>('all')
  const [selected, setSelected] = useState<TransferEdge | null>(null)

  const edges = data?.eligibility.edges ?? []
  const facilities = useMemo(() => {
    const namesById = new Map<string, string>()
    for (const edge of edges) {
      namesById.set(edge.donor_facility_id, edge.donor_facility_name)
      namesById.set(edge.receiver_facility_id, edge.receiver_facility_name)
    }
    return [...namesById].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name))
  }, [edges])
  const medicines = useMemo(() => {
    const namesById = new Map(edges.map((edge) => [edge.medicine_id, edge.medicine_name]))
    return [...namesById].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name))
  }, [edges])
  const expiryByBatchId = useMemo(
    () => new Map((data?.expiry?.batches ?? []).map((batch) => [batch.batch_id, batch])),
    [data?.expiry],
  )
  const batchesForEdge = (edge: TransferEdge) =>
    edge.eligible_donor_batch_ids
      .map((batchId) => expiryByBatchId.get(batchId))
      .filter((batch): batch is ExpiryBatch => batch !== undefined)

  const filteredEdges = edges.filter((edge) => {
    const facilityQuery = facilitySearch.trim().toLocaleLowerCase()
    const medicineQuery = medicineSearch.trim().toLocaleLowerCase()
    const batchRouteQuery = batchRouteSearch.trim().toLocaleLowerCase()
    const batchRecords = batchesForEdge(edge)
    const batchIdentifiers = edge.eligible_donor_batch_ids.join(' ')
    const batchCodes = batchRecords.map((batch) => batch.batch_code).join(' ')
    return (
      `${edge.donor_facility_name} ${edge.receiver_facility_name}`.toLocaleLowerCase().includes(facilityQuery) &&
      edge.medicine_name.toLocaleLowerCase().includes(medicineQuery) &&
      `${batchIdentifiers} ${batchCodes} ${edge.route_id ?? ''}`.toLocaleLowerCase().includes(batchRouteQuery) &&
      (facilityFilter === 'all' ||
        edge.donor_facility_id === facilityFilter ||
        edge.receiver_facility_id === facilityFilter) &&
      (medicineFilter === 'all' || edge.medicine_id === medicineFilter) &&
      (eligibilityFilter === 'all' ||
        (eligibilityFilter === 'eligible' && edge.eligible) ||
        (eligibilityFilter === 'rejected' && !edge.eligible))
    )
  })

  const soonEligibleCount = edges.filter((edge) =>
    edge.eligible && batchesForEdge(edge).some(
      (batch) => batch.status === 'within_7_days' || batch.status === 'within_30_days',
    ),
  ).length

  const columns: SortableColumn<TransferEdge>[] = [
    {
      id: 'facilities',
      header: 'Donor → receiver',
      sortValue: (row) => `${row.donor_facility_name} ${row.receiver_facility_name}`,
      render: (row) => (
        <div className="min-w-52">
          <p className="flex items-center gap-1.5 font-medium text-slate-800"><ArrowUpRight size={13} className="text-[#197c79]" />{row.donor_facility_name}</p>
          <p className="mt-1 flex items-center gap-1.5 text-xs text-slate-500"><ArrowDownLeft size={13} />{row.receiver_facility_name}</p>
        </div>
      ),
    },
    {
      id: 'medicine',
      header: 'Medicine',
      sortValue: (row) => row.medicine_name,
      render: (row) => (
        <div>
          <p className="font-medium text-slate-800">{row.medicine_name}</p>
          <p className="mt-1 text-xs text-slate-500">{row.quantity_unit}</p>
        </div>
      ),
    },
    {
      id: 'eligibility',
      header: 'Eligibility',
      sortValue: (row) => row.eligible ? 0 : 1,
      render: (row) => <EdgeEligibilityBadge eligible={row.eligible} />,
    },
    {
      id: 'receiver_shortage',
      header: 'Receiver shortage',
      sortValue: (row) => row.receiver_shortage,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.receiver_shortage, row.quantity_unit)}</span>,
    },
    {
      id: 'maximum_quantity',
      header: 'Backend max quantity',
      sortValue: (row) => row.maximum_transferable_quantity,
      render: (row) => <span className="whitespace-nowrap font-semibold">{formatQuantity(row.maximum_transferable_quantity, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'route',
      header: 'Route',
      sortValue: (row) => row.route_id,
      render: (row) => (
        <div>
          <p className="font-mono text-xs text-slate-700">{row.route_id ?? 'No route ID'}</p>
          <div className="mt-1"><RouteBadge available={row.route_available} /></div>
        </div>
      ),
    },
    {
      id: 'batches',
      header: 'Arrival-valid batch IDs',
      sortValue: (row) => row.eligible_donor_batch_ids[0] ?? null,
      render: (row) => (
        <div className="max-w-48 text-xs text-slate-700">
          {row.eligible_donor_batch_ids.length === 0
            ? 'None returned'
            : `${row.eligible_donor_batch_ids.slice(0, 2).join(', ')}${row.eligible_donor_batch_ids.length > 2 ? ` +${row.eligible_donor_batch_ids.length - 2}` : ''}`}
        </div>
      ),
    },
    {
      id: 'arrival',
      header: 'Estimated arrival',
      sortValue: (row) => row.estimated_arrival_date,
      render: (row) => <span className="whitespace-nowrap">{formatDate(row.estimated_arrival_date)}</span>,
    },
    {
      id: 'expiry',
      header: 'Batch expiry',
      sortValue: (row) => {
        const dates = batchesForEdge(row).map((batch) => batch.expires_on).sort()
        return dates[0] ?? null
      },
      render: (row) => (
        <ExpiryBadge
          edge={row}
          batchListAvailable={data?.expiry !== null && data?.expiry !== undefined}
          batchRecords={batchesForEdge(row)}
        />
      ),
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Stock Rescue Network"
        description="Explore backend-checked donor-to-receiver edges, route feasibility and batch validity. These are candidates for human review, not transfer orders."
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
          <span className="font-medium text-slate-700">Dataset: {data.eligibility.dataset_id}</span>
          <span className={`rounded-full px-2 py-1 font-semibold ${data.eligibility.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
            {data.eligibility.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
          </span>
          <span>As of {formatDate(data.eligibility.as_of_date)}</span>
          <span>Eligibility is not allocation, approval or dispatch.</span>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      {error && (
        <div className="space-y-3">
          <ErrorState title="Transfer eligibility could not be loaded" message={error.message} />
          <button type="button" onClick={() => void refresh()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Candidate edges" value={edges.length} detail="Independent donor–receiver–medicine checks" icon={Truck} tone="navy" />
            <StatCard label="Eligible candidates" value={data.eligibility.eligible_edge_count} detail="Backend eligibility result" icon={ShieldCheck} tone="teal" />
            <StatCard label="Rejected candidates" value={data.eligibility.rejected_edge_count} detail="Backend rejection result" icon={CircleAlert} tone="rose" />
            <StatCard label="Eligible edges with expiry ≤30d" value={data.expiry ? soonEligibleCount : '—'} detail={data.expiry ? 'Mapped from the same-dataset batch expiry response' : 'Batch expiry dates unavailable'} icon={CalendarClock} tone="amber" />
          </div>

          <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-5 text-amber-900">
            Eligibility records are independent candidates. They may compete for donor stock or route capacity; no global allocation is made here. The API does not provide a receiver risk level or urgency score, so receiver shortage is shown as returned rather than labeled as urgency.
          </div>

          {data.expiryError && (
            <ErrorState
              title="Batch expiry dates are unavailable"
              message={`${data.expiryError} Eligibility and arrival-validity indicators still come from the transfer API.`}
            />
          )}

          <SectionCard
            title="Find transfer candidates"
            description="Search both donor and receiver names, medicine, batch identifiers/codes and route ID."
          >
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
              <label className="text-xs font-medium text-slate-600">
                Search facility
                <input type="search" value={facilitySearch} onChange={(event) => setFacilitySearch(event.target.value)} placeholder="Donor or receiver" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Facility filter
                <select value={facilityFilter} onChange={(event) => setFacilityFilter(event.target.value)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All facilities</option>
                  {facilities.map((facility) => <option key={facility.id} value={facility.id}>{facility.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Search medicine
                <input type="search" value={medicineSearch} onChange={(event) => setMedicineSearch(event.target.value)} placeholder="Medicine name" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Medicine filter
                <select value={medicineFilter} onChange={(event) => setMedicineFilter(event.target.value)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All medicines</option>
                  {medicines.map((medicine) => <option key={medicine.id} value={medicine.id}>{medicine.name}</option>)}
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Search batch or route
                <input type="search" value={batchRouteSearch} onChange={(event) => setBatchRouteSearch(event.target.value)} placeholder="Batch ID, code or route" className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700" />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Eligibility
                <select value={eligibilityFilter} onChange={(event) => setEligibilityFilter(event.target.value as 'all' | 'eligible' | 'rejected')} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All candidates</option>
                  <option value="eligible">Eligible only</option>
                  <option value="rejected">Rejected only</option>
                </select>
              </label>
            </div>
          </SectionCard>

          {error && <ErrorState title="Refresh failed; showing the last loaded data" message={error.message} />}

          <SectionCard
            title="Donor-to-receiver eligibility edges"
            description="Eligible quantity is an edge-level backend bound, not a reserved or approved quantity. Batch IDs are validity candidates, not per-batch allocations."
            actions={<span className="text-xs text-slate-500">{filteredEdges.length} of {edges.length} edges</span>}
          >
            {filteredEdges.length === 0 ? (
              <EmptyState title="No transfer candidates match" description="Change or clear the search and eligibility filter to view matching edges." />
            ) : (
              <SortableTable
                columns={columns}
                rows={filteredEdges}
                rowKey={(row) => `${row.donor_facility_id}-${row.receiver_facility_id}-${row.medicine_id}-${row.route_id ?? 'no-route'}`}
                rowLabel={(row) => `Open ${row.eligible ? 'eligible' : 'rejected'} transfer candidate for ${row.medicine_name} from ${row.donor_facility_name} to ${row.receiver_facility_name}`}
                initialSort={{ id: 'receiver_shortage', direction: 'desc' }}
                onRowSelect={setSelected}
                pageSize={50}
              />
            )}
          </SectionCard>
        </>
      )}

      {data && selected && (
        <RecordDetailPanel
          title={`${selected.donor_facility_name} → ${selected.receiver_facility_name}`}
          subtitle={`${selected.medicine_name} · ${selected.quantity_unit}`}
          onClose={() => setSelected(null)}
        >
          <div className="mb-5 flex flex-wrap items-center gap-2">
            <EdgeEligibilityBadge eligible={selected.eligible} />
            <RouteBadge available={selected.route_available} />
            <ExpiryBadge
              edge={selected}
              batchListAvailable={data.expiry !== null}
              batchRecords={batchesForEdge(selected)}
            />
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${data.eligibility.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {data.eligibility.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
            </span>
          </div>

          <dl className="grid gap-2 sm:grid-cols-2">
            <DetailMetric label="Donor facility" value={selected.donor_facility_name} />
            <DetailMetric label="Receiving facility" value={selected.receiver_facility_name} />
            <DetailMetric label="Medicine" value={selected.medicine_name} />
            <DetailMetric label="Quantity unit" value={selected.quantity_unit} />
            <DetailMetric label="Backend eligibility" value={selected.eligible ? 'Eligible candidate' : 'Rejected candidate'} />
            <DetailMetric label="Maximum transferable quantity · edge bound" value={formatQuantity(selected.maximum_transferable_quantity, selected.quantity_unit, 0)} />
            <DetailMetric label="Receiver shortage" value={formatQuantity(selected.receiver_shortage, selected.quantity_unit)} />
            <DetailMetric label="Donor usable stock" value={formatQuantity(selected.donor_usable_stock, selected.quantity_unit, 0)} />
            <DetailMetric label="Donor safety stock" value={formatQuantity(selected.donor_safety_stock, selected.quantity_unit, 0)} />
            <DetailMetric label="Route ID" value={selected.route_id ?? 'No route returned'} />
            <DetailMetric label="Route availability" value={selected.route_available ? 'Available' : 'Unavailable'} />
            <DetailMetric label="Route travel time" value={selected.route_travel_time_hours === null ? 'Not available' : `${selected.route_travel_time_hours} hours`} />
            <DetailMetric label="Route capacity" value={selected.route_capacity === null ? 'Not available' : formatQuantity(selected.route_capacity, selected.quantity_unit, 0)} />
            <DetailMetric label="Estimated arrival" value={formatDate(selected.estimated_arrival_date)} />
            <DetailMetric label="Batch expiry eligibility" value={selected.batch_expiry_eligible ? 'At least one valid donor batch returned' : 'No valid donor batch returned'} />
          </dl>

          <section className="mt-6" aria-labelledby="candidate-batches-heading">
            <h3 id="candidate-batches-heading" className="mb-3 text-sm font-semibold text-[#102b3a]">Arrival-valid donor batch IDs</h3>
            {selected.eligible_donor_batch_ids.length === 0 ? (
              <p className="text-sm text-slate-500">The API returned no donor batch IDs for this edge.</p>
            ) : (
              <ul className="space-y-2">
                {selected.eligible_donor_batch_ids.map((batchId) => {
                  const batch = expiryByBatchId.get(batchId)
                  return (
                    <li key={batchId} className="rounded-md border border-slate-100 p-3">
                      <p className="break-all font-mono text-xs font-medium text-slate-700">{batchId}</p>
                      {batch ? (
                        <p className="mt-1 text-xs text-slate-500">
                          {batch.batch_code} · expires {formatDate(batch.expires_on)} ({batch.days_until_expiry} days) · {formatQuantity(batch.unreserved_quantity, batch.quantity_unit, 0)} unreserved
                        </p>
                      ) : (
                        <p className="mt-1 text-xs text-slate-500">Batch date and quantity were not returned by the matching expiry response.</p>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </section>

          <section className="mt-6" aria-labelledby="eligibility-reasons-heading">
            <h3 id="eligibility-reasons-heading" className="mb-2 text-sm font-semibold text-[#102b3a]">
              {selected.eligible ? 'Backend eligibility evidence' : 'Backend rejection reasons'}
            </h3>
            {selected.rejection_reasons.length > 0 ? (
              <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
                {selected.rejection_reasons.map((reason) => <li key={reason}><code className="text-xs">{reason}</code></li>)}
              </ul>
            ) : selected.eligible ? (
              <p className="text-sm leading-6 text-slate-600">
                The backend marked this edge eligible and returned the route, donor stock, shortage, maximum quantity, arrival estimate and batch-validity fields above.
              </p>
            ) : (
              <p className="text-sm text-slate-600">The backend marked this edge ineligible but returned no rejection reason.</p>
            )}
          </section>

          <p className="mt-6 rounded-md border border-amber-200 bg-amber-50 p-4 text-xs leading-5 text-amber-900">
            This is a planning candidate only. It does not allocate shared inventory, reserve route capacity, create a transfer order, approve a transfer or dispatch stock. Other edges may compete for the same resources.
          </p>
        </RecordDetailPanel>
      )}
    </div>
  )
}
