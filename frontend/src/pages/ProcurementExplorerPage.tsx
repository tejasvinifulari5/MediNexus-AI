import { useMemo, useState } from 'react'
import { CalendarDays, CircleAlert, PackageCheck, RefreshCw, Search, Truck } from 'lucide-react'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { SortableTable, type SortableColumn } from '../components/SortableTable'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'
import { useApiCollection } from '../hooks/useApiCollection'
import type { ProcurementRecommendation, ProcurementRecommendationsResponse } from '../types/api'

type GapFilter = 'all' | 'gap' | 'no_gap'
type SupplierFilter = 'all' | 'available' | 'unavailable'

function formatQuantity(value: number | null | undefined, unit: string, digits = 0) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)} ${unit}`
}

function formatDate(value: string | null | undefined) {
  if (!value) return 'Not available'
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function DetailMetric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

function GapBadge({ gap }: { gap: number }) {
  return gap > 0
    ? <StatusBadge status="high" label="Gap detected" />
    : <StatusBadge status="low" label="No gap detected" />
}

export function ProcurementExplorerPage() {
  const { data, loading, refreshing, error, refresh } =
    useApiCollection<ProcurementRecommendationsResponse>('/api/v1/procurement/recommendations')
  const [medicineSearch, setMedicineSearch] = useState('')
  const [gapFilter, setGapFilter] = useState<GapFilter>('all')
  const [supplierFilter, setSupplierFilter] = useState<SupplierFilter>('all')
  const [selected, setSelected] = useState<ProcurementRecommendation | null>(null)

  const recommendations = data?.recommendations ?? []
  const gapCount = recommendations.filter((record) => record.estimated_procurement_gap > 0).length
  const inboundMedicineCount = recommendations.filter(
    (record) => record.confirmed_inbound_within_lead_time > 0,
  ).length
  const inconsistentSuggestionCount = recommendations.filter(
    (record) => record.estimated_procurement_gap <= 0 && record.suggested_order_quantity > 0,
  ).length
  const suggestedByUnit = useMemo(() => {
    const totals = new Map<string, number>()
    for (const record of recommendations) {
      if (record.estimated_procurement_gap <= 0) continue
      totals.set(
        record.quantity_unit,
        (totals.get(record.quantity_unit) ?? 0) + record.suggested_order_quantity,
      )
    }
    return [...totals.entries()].sort(([left], [right]) => left.localeCompare(right))
  }, [recommendations])

  const query = medicineSearch.trim().toLocaleLowerCase()
  const filteredRecommendations = recommendations.filter((record) => (
    record.medicine_name.toLocaleLowerCase().includes(query) &&
    (gapFilter === 'all' ||
      (gapFilter === 'gap' && record.estimated_procurement_gap > 0) ||
      (gapFilter === 'no_gap' && record.estimated_procurement_gap <= 0)) &&
    (supplierFilter === 'all' ||
      (supplierFilter === 'available' && record.recommended_supplier_name !== null) ||
      (supplierFilter === 'unavailable' && record.recommended_supplier_name === null))
  ))

  const columns: SortableColumn<ProcurementRecommendation>[] = [
    {
      id: 'medicine',
      header: 'Medicine / unit',
      sortValue: (row) => row.medicine_name,
      render: (row) => (
        <div>
          <p className="font-semibold text-slate-800">{row.medicine_name}</p>
          <p className="mt-1 text-xs text-slate-500">{row.quantity_unit}</p>
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Gap status',
      sortValue: (row) => row.estimated_procurement_gap > 0 ? 0 : 1,
      render: (row) => <GapBadge gap={row.estimated_procurement_gap} />,
    },
    {
      id: 'usable_stock',
      header: 'Usable network stock',
      sortValue: (row) => row.current_usable_network_stock,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.current_usable_network_stock, row.quantity_unit)}</span>,
    },
    {
      id: 'safety_stock',
      header: 'Safety stock',
      sortValue: (row) => row.safety_stock,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.safety_stock, row.quantity_unit)}</span>,
    },
    {
      id: 'forecast_demand',
      header: 'Forecast during lead time',
      sortValue: (row) => row.forecast_network_demand_during_lead_time,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.forecast_network_demand_during_lead_time, row.quantity_unit, 2)}</span>,
    },
    {
      id: 'confirmed_inbound',
      header: 'Confirmed inbound',
      sortValue: (row) => row.confirmed_inbound_within_lead_time,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.confirmed_inbound_within_lead_time, row.quantity_unit)}</span>,
    },
    {
      id: 'gap',
      header: 'Estimated gap',
      sortValue: (row) => row.estimated_procurement_gap,
      render: (row) => <span className={`whitespace-nowrap font-semibold ${row.estimated_procurement_gap > 0 ? 'text-rose-700' : 'text-slate-700'}`}>{formatQuantity(row.estimated_procurement_gap, row.quantity_unit, 2)}</span>,
    },
    {
      id: 'suggested_quantity',
      header: 'Suggested order quantity',
      sortValue: (row) => row.suggested_order_quantity,
      render: (row) => <span className="whitespace-nowrap font-semibold">{formatQuantity(row.suggested_order_quantity, row.quantity_unit)}</span>,
    },
    {
      id: 'supplier',
      header: 'Supplier option',
      sortValue: (row) => row.recommended_supplier_name,
      render: (row) => (
        <div className="min-w-36">
          <p className="font-medium text-slate-800">{row.recommended_supplier_name ?? 'No suitable supplier'}</p>
          {row.recommended_supplier_name && <p className="mt-1 text-xs text-slate-500">Selected option; not an order</p>}
        </div>
      ),
    },
    {
      id: 'lead_time',
      header: 'Planning lead time',
      sortValue: (row) => row.planning_lead_time_days,
      render: (row) => <span className="whitespace-nowrap">{row.suitable_suppliers.length > 0 ? `${row.planning_lead_time_days} days` : 'Not available'}</span>,
    },
    {
      id: 'expected_delivery',
      header: 'Estimated delivery',
      sortValue: (row) => row.expected_delivery_date,
      render: (row) => <span className="whitespace-nowrap">{formatDate(row.expected_delivery_date)}</span>,
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Procurement Intelligence"
        description="Review network-level medicine gaps against usable stock, forecast demand, confirmed inbound supply and supplier lead times. Recommendations require human review; no purchase orders are created."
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
          <span>All recommendations are network-level; the endpoint does not return facility-level procurement needs.</span>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      {error && (
        <div className="space-y-3">
          <ErrorState title="Procurement recommendations could not be loaded" message={error.message} />
          <button type="button" onClick={() => void refresh()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Medicines with a procurement gap" value={gapCount} detail="Count of network recommendations with a positive estimated gap" icon={CircleAlert} tone={gapCount > 0 ? 'amber' : 'teal'} />
            <StatCard label="Urgent procurement requirements" value="Not provided" detail="The API has no urgency classification or threshold" icon={CalendarDays} tone="navy" />
            <StatCard label="Medicines with confirmed inbound" value={inboundMedicineCount} detail="Positive inbound quantity within the planning lead time" icon={Truck} tone="teal" />
            {suggestedByUnit.length > 0 ? suggestedByUnit.map(([unit, quantity]) => (
              <StatCard
                key={unit}
                label={`Suggested quantity · ${unit}`}
                value={new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 }).format(quantity)}
                detail="Sum for gap-positive medicines in this unit only"
                icon={PackageCheck}
                tone="navy"
              />
            )) : (
              <StatCard label="Suggested quantity" value="0" detail="No positive procurement gaps returned" icon={PackageCheck} tone="navy" />
            )}
          </div>

          <div className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-xs leading-5 text-slate-600">
            <p className="font-semibold text-[#102b3a]">Scope and interpretation</p>
            <ul className="mt-1 list-disc space-y-1 pl-4">
              <li>Quantities are grouped by each medicine's declared unit; unlike units are never added together.</li>
              <li>The API returns no facility field, so facility search and facility-specific purchasing advice are unavailable. These are network totals, not a physical count at any one site.</li>
              <li>No urgency band is returned. “Gap detected” means only that the backend's estimated procurement gap is greater than zero.</li>
              <li>Supplier prices, costs, and purchase-order IDs or dates are not exposed by this endpoint.</li>
            </ul>
          </div>

          {inconsistentSuggestionCount > 0 && (
            <ErrorState
              title="Inconsistent procurement values returned"
              message={`${inconsistentSuggestionCount} recommendation(s) have no estimated gap but a positive suggested order quantity. They are excluded from suggested-quantity rollups; inspect the detail before acting.`}
            />
          )}

          {error && <ErrorState title="Refresh failed; showing the last loaded data" message={error.message} />}

          <SectionCard
            title="Find procurement recommendations"
            description="Search by medicine, then narrow by detected gap and supplier availability. Urgency and facility-level filtering are unavailable in this network-level API."
          >
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <label className="text-xs font-medium text-slate-600">
                Search medicine
                <span className="relative mt-2 block">
                  <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                  <input
                    type="search"
                    value={medicineSearch}
                    onChange={(event) => setMedicineSearch(event.target.value)}
                    placeholder="Medicine name"
                    className="block w-full rounded-md border border-slate-200 bg-white py-2 pl-9 pr-3 text-sm font-normal text-slate-700"
                  />
                </span>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Facility search
                <input
                  type="search"
                  disabled
                  aria-describedby="facility-search-limitation"
                  placeholder="Not available in network response"
                  className="mt-2 block w-full cursor-not-allowed rounded-md border border-slate-200 bg-slate-50 px-3 py-2 text-sm font-normal text-slate-500"
                />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Procurement gap
                <select value={gapFilter} onChange={(event) => setGapFilter(event.target.value as GapFilter)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All gap states</option>
                  <option value="gap">Gap detected</option>
                  <option value="no_gap">No gap detected</option>
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Supplier option
                <select value={supplierFilter} onChange={(event) => setSupplierFilter(event.target.value as SupplierFilter)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All supplier states</option>
                  <option value="available">Recommended supplier available</option>
                  <option value="unavailable">No supplier recommendation</option>
                </select>
              </label>
              <p id="facility-search-limitation" className="text-xs text-slate-500 sm:col-span-2 xl:col-span-4">
                Facility search is disabled because this endpoint returns no facility IDs or names.
              </p>
            </div>
          </SectionCard>

          <SectionCard
            title="Network procurement recommendations"
            description="Current usable stock excludes reserved and expired units. Forecast demand, confirmed inbound and safety stock are network-level values; each quantity remains in the medicine's own unit."
            actions={<span className="text-xs text-slate-500">{filteredRecommendations.length} of {recommendations.length} medicines</span>}
          >
            {filteredRecommendations.length === 0 ? (
              <EmptyState title="No recommendations match" description="Change or clear the medicine search and filters to view matching network recommendations." />
            ) : (
              <SortableTable
                columns={columns}
                rows={filteredRecommendations}
                rowKey={(row) => row.medicine_id}
                rowLabel={(row) => `Open procurement recommendation for ${row.medicine_name}`}
                initialSort={{ id: 'gap', direction: 'desc' }}
                onRowSelect={setSelected}
                pageSize={20}
              />
            )}
          </SectionCard>
        </>
      )}

      {data && selected && (
        <RecordDetailPanel
          title={selected.medicine_name}
          subtitle={`Network procurement evidence · ${selected.quantity_unit}`}
          onClose={() => setSelected(null)}
        >
          <div className="mb-5 flex flex-wrap items-center gap-2">
            <GapBadge gap={selected.estimated_procurement_gap} />
            {selected.recommended_supplier_name
              ? <StatusBadge status="connected" label="Supplier option selected by backend" />
              : <StatusBadge status="unavailable" label="No suitable supplier" />}
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
            </span>
          </div>

          <p className="mb-4 text-xs text-slate-500">Dataset as of {formatDate(data.as_of_date)}. No purchase order is created or approved by this recommendation.</p>
          <dl className="grid gap-2 sm:grid-cols-2">
            <DetailMetric label="Quantity unit" value={selected.quantity_unit} />
            <DetailMetric label="Current usable network stock" value={formatQuantity(selected.current_usable_network_stock, selected.quantity_unit)} />
            <DetailMetric label="Safety stock" value={formatQuantity(selected.safety_stock, selected.quantity_unit)} />
            <DetailMetric label="Forecast demand during lead time" value={formatQuantity(selected.forecast_network_demand_during_lead_time, selected.quantity_unit, 2)} />
            <DetailMetric label="Planning lead time" value={selected.suitable_suppliers.length > 0 ? `${selected.planning_lead_time_days} days` : 'Not available'} />
            <DetailMetric label="Confirmed inbound within lead time" value={formatQuantity(selected.confirmed_inbound_within_lead_time, selected.quantity_unit)} />
            <DetailMetric label="Overdue open-order quantity" value={formatQuantity(selected.overdue_open_order_quantity, selected.quantity_unit)} />
            <DetailMetric label="Estimated procurement gap" value={formatQuantity(selected.estimated_procurement_gap, selected.quantity_unit, 2)} />
            <DetailMetric label="Suggested order quantity" value={formatQuantity(selected.suggested_order_quantity, selected.quantity_unit)} />
            <DetailMetric label="Backend-selected supplier option" value={selected.recommended_supplier_name ?? 'None returned'} />
            <DetailMetric label="Estimated delivery date" value={formatDate(selected.expected_delivery_date)} />
          </dl>

          <div className="mt-5 rounded-md border border-slate-200 bg-slate-50 p-4 text-xs leading-5 text-slate-600">
            <p className="font-semibold text-[#102b3a]">Backend explanation</p>
            <p className="mt-1">{selected.explanation}</p>
          </div>

          <SectionCard
            title="Supplier options returned"
            description="The recommended flag and lead times come from the API. Estimated delivery dates are calculated from the dataset as-of date and supplier lead time; they are not scheduled purchase-order dates."
            className="mt-5"
          >
            {selected.suitable_suppliers.length === 0 ? (
              <EmptyState title="No suitable supplier returned" description="The backend did not expose a supplier option for this medicine." />
            ) : (
              <ul className="space-y-2">
                {selected.suitable_suppliers.map((supplier) => (
                  <li key={supplier.supplier_id} className="rounded-md border border-slate-100 p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-medium text-slate-800">{supplier.supplier_name}</p>
                      {supplier.recommended
                        ? <StatusBadge status="connected" label="Backend recommended" />
                        : <span className="text-xs text-slate-500">Suitable option</span>}
                    </div>
                    <p className="mt-2 text-xs text-slate-600">
                      Lead time: {supplier.lead_time_days} days · Minimum order quantity: {formatQuantity(supplier.minimum_order_quantity, selected.quantity_unit)} · Estimated delivery: {formatDate(supplier.expected_delivery_date)}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>

          <div className="mt-5 rounded-md border border-amber-200 bg-amber-50 p-4 text-xs leading-5 text-amber-900">
            <p className="font-semibold">Not a purchasing action</p>
            <p className="mt-1">This is a network-level analytical recommendation, not an order or supplier quote. Prices, costs, facility allocation, and real supplier availability are not provided by the API.</p>
          </div>
        </RecordDetailPanel>
      )}
    </div>
  )
}
