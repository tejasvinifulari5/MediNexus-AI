import { useMemo, useState } from 'react'
import { Boxes, PackageSearch, RefreshCw, ShieldAlert, Truck } from 'lucide-react'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { SortableTable, type SortableColumn } from '../components/SortableTable'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'
import { useApiCollection } from '../hooks/useApiCollection'
import type { InventoryPosition, InventoryPositionResponse } from '../types/api'

type StockCondition = 'all' | 'zero' | 'below_safety' | 'at_safety' | 'above_safety' | 'no_target'

function formatQuantity(value: number | null | undefined, unit: string, digits = 1) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: digits }).format(value)} ${unit}`
}

function formatDate(value: string) {
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function conditionOf(position: InventoryPosition): Exclude<StockCondition, 'all'> {
  if (position.unexpired_usable_quantity === 0) return 'zero'
  if (position.safety_stock === 0) return 'no_target'
  if (position.unexpired_usable_quantity < position.safety_stock) return 'below_safety'
  if (position.unexpired_usable_quantity === position.safety_stock) return 'at_safety'
  return 'above_safety'
}

function ConditionBadge({ position }: { position: InventoryPosition }) {
  const condition = conditionOf(position)
  if (condition === 'zero' || condition === 'below_safety') {
    return <StatusBadge status="critical" label={condition === 'zero' ? 'Zero usable' : 'Below safety stock'} />
  }
  if (condition === 'at_safety') return <StatusBadge status="high" label="At safety stock" />
  if (condition === 'above_safety') return <StatusBadge status="low" label="Above safety stock" />
  return <span className="inline-flex rounded-full border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-semibold text-slate-600">No safety target</span>
}

function Metric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

export function InventoryExplorerPage() {
  const { data, loading, refreshing, error, refresh } =
    useApiCollection<InventoryPositionResponse>('/api/v1/inventory-positions')
  const [facilitySearch, setFacilitySearch] = useState('')
  const [medicineSearch, setMedicineSearch] = useState('')
  const [facilityFilter, setFacilityFilter] = useState('all')
  const [medicineFilter, setMedicineFilter] = useState('all')
  const [conditionFilter, setConditionFilter] = useState<StockCondition>('all')
  const [selected, setSelected] = useState<InventoryPosition | null>(null)

  const positions = data?.positions ?? []
  const facilities = useMemo(
    () =>
      [...new Map(positions.map((position) => [position.facility_id, position.facility_name])).entries()]
        .map(([id, name]) => ({ id, name }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [positions],
  )
  const medicines = useMemo(
    () =>
      [...new Map(positions.map((position) => [position.medicine_id, position.medicine_name])).entries()]
        .map(([id, name]) => ({ id, name }))
        .sort((a, b) => a.name.localeCompare(b.name)),
    [positions],
  )

  const filteredPositions = positions.filter((position) => {
    const facilityMatches = position.facility_name.toLocaleLowerCase().includes(facilitySearch.trim().toLocaleLowerCase())
    const medicineMatches = position.medicine_name.toLocaleLowerCase().includes(medicineSearch.trim().toLocaleLowerCase())
    return (
      facilityMatches &&
      medicineMatches &&
      (facilityFilter === 'all' || position.facility_id === facilityFilter) &&
      (medicineFilter === 'all' || position.medicine_id === medicineFilter) &&
      (conditionFilter === 'all' || conditionOf(position) === conditionFilter)
    )
  })

  const belowOrZeroCount = positions.filter(
    (position) => position.unexpired_usable_quantity === 0 || position.unexpired_usable_quantity < position.safety_stock,
  ).length
  const withIncomingCount = positions.filter((position) => position.confirmed_incoming_quantity > 0).length

  const columns: SortableColumn<InventoryPosition>[] = [
    {
      id: 'facility',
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
      id: 'unit',
      header: 'Unit',
      sortValue: (row) => row.quantity_unit,
      render: (row) => <span className="whitespace-nowrap">{row.quantity_unit}</span>,
    },
    {
      id: 'physical',
      header: 'Physical on-hand',
      sortValue: (row) => row.physical_on_hand_quantity,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.physical_on_hand_quantity, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'reserved',
      header: 'Reserved',
      sortValue: (row) => row.reserved_quantity,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.reserved_quantity, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'usable',
      header: 'Usable stock',
      sortValue: (row) => row.unexpired_usable_quantity,
      render: (row) => (
        <div className="space-y-1.5">
          <span className="block whitespace-nowrap font-semibold">{formatQuantity(row.unexpired_usable_quantity, row.quantity_unit, 0)}</span>
          <ConditionBadge position={row} />
        </div>
      ),
    },
    {
      id: 'incoming',
      header: 'Confirmed incoming',
      sortValue: (row) => row.confirmed_incoming_quantity,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.confirmed_incoming_quantity, row.quantity_unit, 0)}</span>,
    },
    {
      id: 'projected',
      header: 'Projected available · 14d',
      sortValue: (row) => row.projected_available_inventory_14_days,
      render: (row) => (
        <span className="whitespace-nowrap rounded bg-[#edf7f5] px-2 py-1 font-medium text-[#176a66]">
          {formatQuantity(row.projected_available_inventory_14_days, row.quantity_unit)}
        </span>
      ),
    },
    {
      id: 'safety',
      header: 'Safety stock',
      sortValue: (row) => row.safety_stock,
      render: (row) => <span className="whitespace-nowrap">{formatQuantity(row.safety_stock, row.quantity_unit, 0)}</span>,
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Inventory Explorer"
        description="Inspect physical and usable medicine stock, confirmed inbound supply, and 14-day projected availability by facility and medicine."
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
          <span>Position values stay specific to each medicine unit.</span>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      {error && (
        <div className="space-y-3">
          <ErrorState title="Inventory positions could not be loaded" message={error.message} />
          <button type="button" onClick={() => void refresh()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry
          </button>
        </div>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            <StatCard label="Inventory positions" value={positions.length} detail="Facility–medicine records returned" icon={Boxes} tone="navy" />
            <StatCard label="Facilities" value={facilities.length} detail="Represented in this response" icon={PackageSearch} tone="teal" />
            <StatCard label="Medicines" value={medicines.length} detail="Represented in this response" icon={Boxes} tone="navy" />
            <StatCard label="Zero or below safety stock" value={belowOrZeroCount} detail="Position count; no units combined" icon={ShieldAlert} tone="rose" />
            <StatCard label="Positions with incoming" value={withIncomingCount} detail="Confirmed inbound quantity is positive" icon={Truck} tone="amber" />
          </div>

          <SectionCard
            title="Find inventory positions"
            description="Search and filter the full response locally. These controls do not change backend records."
          >
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              <label className="text-xs font-medium text-slate-600">
                Search facility
                <input
                  type="search"
                  value={facilitySearch}
                  onChange={(event) => setFacilitySearch(event.target.value)}
                  placeholder="Facility name"
                  className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700"
                />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Search medicine
                <input
                  type="search"
                  value={medicineSearch}
                  onChange={(event) => setMedicineSearch(event.target.value)}
                  placeholder="Medicine name"
                  className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700"
                />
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
                Stock condition
                <select value={conditionFilter} onChange={(event) => setConditionFilter(event.target.value as StockCondition)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All conditions</option>
                  <option value="zero">Zero usable</option>
                  <option value="below_safety">Below safety stock</option>
                  <option value="at_safety">At safety stock</option>
                  <option value="above_safety">Above safety stock</option>
                  <option value="no_target">No safety-stock target</option>
                </select>
              </label>
            </div>
          </SectionCard>

          {error && <ErrorState title="Refresh failed; showing the last loaded data" message={error.message} />}

          <SectionCard
            title="Facility inventory positions"
            description="Physical stock and 14-day projected availability are shown separately. Select a row to inspect demand and inbound details."
            actions={<span className="text-xs text-slate-500">{filteredPositions.length} of {positions.length} positions</span>}
          >
            {filteredPositions.length === 0 ? (
              <EmptyState title="No inventory positions match" description="Change or clear the search and filters to see matching positions." />
            ) : (
              <SortableTable
                columns={columns}
                rows={filteredPositions}
                rowKey={(row) => `${row.facility_id}-${row.medicine_id}`}
                rowLabel={(row) => `Open inventory details for ${row.medicine_name} at ${row.facility_name}`}
                initialSort={{ id: 'facility', direction: 'asc' }}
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
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
              {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
            </span>
            <span className="text-xs text-slate-500">As of {formatDate(data.as_of_date)}</span>
            <ConditionBadge position={selected} />
          </div>

          <h3 className="mb-3 text-sm font-semibold text-[#102b3a]">Stock position</h3>
          <dl className="grid gap-2 sm:grid-cols-2">
            <Metric label="Physical on-hand" value={formatQuantity(selected.physical_on_hand_quantity, selected.quantity_unit, 0)} />
            <Metric label="Reserved" value={formatQuantity(selected.reserved_quantity, selected.quantity_unit, 0)} />
            <Metric label="Expired" value={formatQuantity(selected.expired_quantity, selected.quantity_unit, 0)} />
            <Metric label="Unexpired usable" value={formatQuantity(selected.unexpired_usable_quantity, selected.quantity_unit, 0)} />
            <Metric label="Safety stock" value={formatQuantity(selected.safety_stock, selected.quantity_unit, 0)} />
            <Metric label="Confirmed incoming" value={formatQuantity(selected.confirmed_incoming_quantity, selected.quantity_unit, 0)} />
            <Metric label="Incoming within 7 days" value={formatQuantity(selected.incoming_quantity_within_7_days, selected.quantity_unit, 0)} />
            <Metric label="Incoming within 14 days" value={formatQuantity(selected.incoming_quantity_within_14_days, selected.quantity_unit, 0)} />
            <Metric label="Overdue open orders" value={formatQuantity(selected.overdue_open_order_quantity, selected.quantity_unit, 0)} />
            <Metric label="Projected available · 14 days" value={formatQuantity(selected.projected_available_inventory_14_days, selected.quantity_unit)} />
          </dl>

          <h3 className="mb-3 mt-6 text-sm font-semibold text-[#102b3a]">Demand evidence</h3>
          <dl className="grid gap-2 sm:grid-cols-2">
            <Metric label="Average recent daily demand" value={`${formatQuantity(selected.average_recent_daily_demand, selected.quantity_unit)}/day`} />
            <Metric label="Forecast demand · 7 days" value={formatQuantity(selected.forecast_demand_next_7_days, selected.quantity_unit)} />
            <Metric label="Forecast demand · 14 days" value={formatQuantity(selected.forecast_demand_next_14_days, selected.quantity_unit)} />
            <Metric label="Safeguarded demand · 7 days" value={formatQuantity(selected.safeguarded_demand_next_7_days, selected.quantity_unit)} />
            <Metric label="Safeguarded demand · 14 days" value={formatQuantity(selected.safeguarded_demand_next_14_days, selected.quantity_unit)} />
            <Metric label="Recent-demand safeguard applied" value={selected.recent_demand_safeguard_applied ? 'Yes' : 'No'} />
          </dl>

          <h3 className="mb-3 mt-6 text-sm font-semibold text-[#102b3a]">Confirmed inbound orders</h3>
          {selected.confirmed_inbound_orders.length === 0 ? (
            <p className="text-sm text-slate-500">No confirmed inbound orders are included in this position.</p>
          ) : (
            <ul className="space-y-2">
              {selected.confirmed_inbound_orders.map((order) => (
                <li key={order.order_id} className="rounded-md border border-slate-100 p-3 text-sm">
                  <p className="font-medium text-slate-700">{order.supplier_name}</p>
                  <p className="mt-1 text-xs text-slate-500">
                    {order.order_id} · {formatQuantity(order.quantity, selected.quantity_unit, 0)} · expected {formatDate(order.expected_on)}
                  </p>
                </li>
              ))}
            </ul>
          )}

          <h3 className="mb-3 mt-6 text-sm font-semibold text-[#102b3a]">Overdue open orders</h3>
          {selected.overdue_open_orders.length === 0 ? (
            <p className="text-sm text-slate-500">No overdue open orders are reported for this position.</p>
          ) : (
            <ul className="space-y-2">
              {selected.overdue_open_orders.map((order) => (
                <li key={order.order_id} className="rounded-md border border-amber-100 bg-amber-50/50 p-3 text-sm">
                  <p className="font-medium text-slate-700">{order.supplier_name}</p>
                  <p className="mt-1 text-xs text-slate-500">
                    {order.order_id} · {formatQuantity(order.quantity, selected.quantity_unit, 0)} · expected {formatDate(order.expected_on)}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </RecordDetailPanel>
      )}
    </div>
  )
}
