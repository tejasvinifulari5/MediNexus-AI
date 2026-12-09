import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useOutletContext } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  Boxes,
  CalendarClock,
  PackageSearch,
  RefreshCw,
} from 'lucide-react'
import {
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
} from 'recharts'
import { apiClient, runTransferOptimization } from '../lib/api'
import type {
  ApiErrorShape,
  ExpiryBatch,
  ExpiryIntelligenceResponse,
  InventoryPosition,
  InventoryPositionResponse,
  RiskLevel,
  StockoutRiskResponse,
  TransferOptimizationResponse,
} from '../types/api'
import { DataTable } from '../components/DataTable'
import { EmptyState, ErrorState, LoadingState } from '../components/States'
import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { StatCard } from '../components/StatCard'
import { StatusBadge } from '../components/StatusBadge'

interface LayoutContext {
  apiStatus: 'checking' | 'connected' | 'unavailable'
  datasetId: string | null
  refreshStatus: () => Promise<void>
  operatorToken: string
  operatorIdentity: { operator_identifier: string; role: string } | null
}

interface DashboardData {
  risks: StockoutRiskResponse
  inventory: InventoryPositionResponse
  expiry: ExpiryIntelligenceResponse
  optimization: TransferOptimizationResponse | null
  optimizationError: ApiErrorShape | null
  fetchedAt: Date
}

const riskColors: Record<RiskLevel, string> = {
  critical: '#c2413b',
  high: '#d97706',
  medium: '#eab308',
  low: '#16827c',
  insufficient_data: '#94a3b8',
}

const riskLevels: RiskLevel[] = ['critical', 'high', 'medium', 'low', 'insufficient_data']

function formatDate(value: string | null | undefined) {
  if (!value) return 'Not projected'
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatQuantity(value: number | null | undefined, unit: string) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value)} ${unit}`
}

function uniqueCount(items: { id: string }[]) {
  return new Set(items.map((item) => item.id)).size
}

function daysUntil(asOfDate: string, targetDate: string | null) {
  if (!targetDate) return Number.POSITIVE_INFINITY
  const start = Date.parse(`${asOfDate.slice(0, 10)}T00:00:00Z`)
  const end = Date.parse(`${targetDate.slice(0, 10)}T00:00:00Z`)
  return Number.isFinite(start) && Number.isFinite(end)
    ? Math.ceil((end - start) / 86_400_000)
    : Number.POSITIVE_INFINITY
}

function DashboardLoading() {
  return (
    <div className="space-y-6" aria-label="Loading dashboard">
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <div key={index} className="h-32 animate-pulse rounded-lg border border-slate-200 bg-white p-5">
            <div className="h-3 w-28 rounded bg-slate-100" />
            <div className="mt-5 h-7 w-16 rounded bg-slate-100" />
            <div className="mt-4 h-3 w-36 rounded bg-slate-100" />
          </div>
        ))}
      </div>
      <LoadingState label="Loading supply intelligence..." />
    </div>
  )
}

export function OverviewPage() {
  const layout = useOutletContext<LayoutContext>()
  const [data, setData] = useState<DashboardData | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<ApiErrorShape | null>(null)
  const [facilityFilter, setFacilityFilter] = useState('all')
  const [medicineFilter, setMedicineFilter] = useState('all')
  const [riskFilter, setRiskFilter] = useState<'all' | RiskLevel>('all')
  const requestId = useRef(0)
  const mounted = useRef(true)
  const hasData = useRef(false)
  const layoutRef = useRef(layout)
  layoutRef.current = layout

  const loadDashboard = useCallback(async () => {
    const request = ++requestId.current
    setError(null)
    setRefreshing(true)
    if (!hasData.current) setLoading(true)
    try {
      const risksResponse = await apiClient.get<StockoutRiskResponse>('/api/v1/stockout-risks')
      const datasetId = risksResponse.data.dataset_id
      const [inventoryResult, expiryResult, optimizationResult] = await Promise.allSettled([
        apiClient.get<InventoryPositionResponse>('/api/v1/inventory-positions', {
          params: { dataset_id: datasetId },
        }),
        apiClient.get<ExpiryIntelligenceResponse>('/api/v1/expiry-intelligence', {
          params: { dataset_id: datasetId },
        }),
        layoutRef.current.operatorIdentity && layoutRef.current.operatorToken.trim()
          ? runTransferOptimization(
              datasetId,
              layoutRef.current.operatorToken,
            )
          : Promise.reject(new Error('Verify a local operator token before running optimization.')),
      ])
      if (inventoryResult.status === 'rejected') throw inventoryResult.reason
      if (expiryResult.status === 'rejected') throw expiryResult.reason
      if (!mounted.current || request !== requestId.current) return
      setData({
        risks: risksResponse.data,
        inventory: inventoryResult.value.data,
        expiry: expiryResult.value.data,
        optimization: optimizationResult.status === 'fulfilled' ? optimizationResult.value : null,
        optimizationError: optimizationResult.status === 'rejected'
          ? optimizationResult.reason as ApiErrorShape
          : null,
        fetchedAt: new Date(),
      })
      hasData.current = true
      await layoutRef.current.refreshStatus()
    } catch (reason) {
      if (!mounted.current || request !== requestId.current) return
      setError(reason as ApiErrorShape)
    } finally {
      if (mounted.current && request === requestId.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [])

  useEffect(() => {
    mounted.current = true
    void loadDashboard()
    return () => {
      mounted.current = false
    }
  }, [])

  const risks = data?.risks.risks ?? []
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

  const filteredRisks = risks.filter(
    (risk) =>
      (facilityFilter === 'all' || risk.facility_id === facilityFilter) &&
      (medicineFilter === 'all' || risk.medicine_id === medicineFilter) &&
      (riskFilter === 'all' || risk.risk_level === riskFilter),
  )
  const filteredInventory = (data?.inventory.positions ?? []).filter(
    (position) =>
      (facilityFilter === 'all' || position.facility_id === facilityFilter) &&
      (medicineFilter === 'all' || position.medicine_id === medicineFilter),
  )
  const filteredBatches = (data?.expiry.batches ?? []).filter(
    (batch) =>
      (facilityFilter === 'all' || batch.facility_id === facilityFilter) &&
      (medicineFilter === 'all' || batch.medicine_id === medicineFilter),
  )

  const riskDistribution = riskLevels.slice(0, 4).map((level) => ({
    name: level[0].toUpperCase() + level.slice(1),
    level,
    count: filteredRisks.filter((risk) => risk.risk_level === level).length,
  }))
  const criticalCount = risks.filter((risk) => risk.risk_level === 'critical').length
  const highCount = risks.filter((risk) => risk.risk_level === 'high').length
  const serviceLevel = data?.optimization?.solver_status === 'optimal'
    ? data.optimization.network_metrics.network_service_level
    : null
  const validServiceLevel = serviceLevel !== null && Number.isFinite(serviceLevel) && serviceLevel >= 0 && serviceLevel <= 1
  const alerts = filteredRisks
    .filter(
      (risk) =>
        ['critical', 'high'].includes(risk.risk_level) ||
        ['critical', 'high'].includes(risk.projected_risk_level_after_confirmed_inbound),
    )
    .sort((a, b) => {
      const aDate = daysUntil(data?.risks.as_of_date ?? '', a.estimated_stockout_date)
      const bDate = daysUntil(data?.risks.as_of_date ?? '', b.estimated_stockout_date)
      return aDate - bDate
    })
    .slice(0, 8)

  const expiryRows = filteredBatches
    .filter((batch) => batch.status === 'expired' || batch.days_until_expiry <= 30)
    .sort((a, b) => a.days_until_expiry - b.days_until_expiry)
    .slice(0, 10)
  const expiredCount = filteredBatches.filter((batch) => batch.status === 'expired').length
  const within7Count = filteredBatches.filter(
    (batch) => batch.status !== 'expired' && batch.days_until_expiry >= 0 && batch.days_until_expiry <= 7,
  ).length
  const within30Count = filteredBatches.filter(
    (batch) => batch.status !== 'expired' && batch.days_until_expiry >= 0 && batch.days_until_expiry <= 30,
  ).length

  const inventoryColumns = [
    {
      key: 'facility_name',
      header: 'Facility / medicine',
      render: (row: InventoryPosition) => (
        <div>
          <p className="font-medium text-slate-800">{row.facility_name}</p>
          <p className="mt-1 text-xs text-slate-500">{row.medicine_name}</p>
        </div>
      ),
    },
    {
      key: 'unexpired_usable_quantity',
      header: 'Usable',
      render: (row: InventoryPosition) => formatQuantity(row.unexpired_usable_quantity, row.quantity_unit),
    },
    {
      key: 'reserved_quantity',
      header: 'Reserved',
      render: (row: InventoryPosition) => formatQuantity(row.reserved_quantity, row.quantity_unit),
    },
    {
      key: 'confirmed_incoming_quantity',
      header: 'Confirmed incoming',
      render: (row: InventoryPosition) => formatQuantity(row.confirmed_incoming_quantity, row.quantity_unit),
    },
    {
      key: 'projected_available_inventory_14_days',
      header: 'Projected available · 14d',
      render: (row: InventoryPosition) =>
        formatQuantity(row.projected_available_inventory_14_days, row.quantity_unit),
    },
    {
      key: 'safety_stock',
      header: 'Safety stock',
      render: (row: InventoryPosition) => formatQuantity(row.safety_stock, row.quantity_unit),
    },
  ]

  const expiryColumns = [
    {
      key: 'medicine_name',
      header: 'Medicine / facility',
      render: (row: ExpiryBatch) => (
        <div>
          <p className="font-medium text-slate-800">{row.medicine_name}</p>
          <p className="mt-1 text-xs text-slate-500">{row.facility_name}</p>
        </div>
      ),
    },
    { key: 'batch_code', header: 'Batch' },
    {
      key: 'unreserved_quantity',
      header: 'Unreserved quantity',
      render: (row: ExpiryBatch) => formatQuantity(row.unreserved_quantity, row.quantity_unit),
    },
    {
      key: 'expires_on',
      header: 'Expiry date',
      render: (row: ExpiryBatch) => formatDate(row.expires_on),
    },
    {
      key: 'status',
      header: 'Status',
      render: (row: ExpiryBatch) => (
        <StatusBadge
          status={row.status === 'expired' ? 'critical' : row.days_until_expiry <= 7 ? 'high' : 'medium'}
          label={row.status.replaceAll('_', ' ')}
        />
      ),
    },
  ]

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Healthcare Supply Intelligence"
        description="Monitor medicine availability and anticipate supply disruptions across your network."
        actions={
          <button
            type="button"
            onClick={() => void loadDashboard()}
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
          <span className="font-medium text-slate-700">Dataset: {data.risks.dataset_id}</span>
          <span className={`rounded-full px-2 py-1 font-semibold ${data.risks.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
            {data.risks.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
          </span>
          <span>As of {formatDate(data.risks.as_of_date)}</span>
          <span>Updated {new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(data.fetchedAt)}</span>
        </div>
      )}

      {data && (
        <div className="grid gap-3 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-3">
          <label className="text-xs font-medium text-slate-600">
            Facility
            <select
              value={facilityFilter}
              onChange={(event) => setFacilityFilter(event.target.value)}
              className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
            >
              <option value="all">All facilities</option>
              {facilities.map((facility) => <option key={facility.id} value={facility.id}>{facility.name}</option>)}
            </select>
          </label>
          <label className="text-xs font-medium text-slate-600">
            Medicine
            <select
              value={medicineFilter}
              onChange={(event) => setMedicineFilter(event.target.value)}
              className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
            >
              <option value="all">All medicines</option>
              {medicines.map((medicine) => <option key={medicine.id} value={medicine.id}>{medicine.name}</option>)}
            </select>
          </label>
          <label className="text-xs font-medium text-slate-600">
            Risk level
            <select
              value={riskFilter}
              onChange={(event) => setRiskFilter(event.target.value as 'all' | RiskLevel)}
              className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700"
            >
              <option value="all">All risk levels</option>
              {riskLevels.map((level) => <option key={level} value={level}>{level.replaceAll('_', ' ')}</option>)}
            </select>
          </label>
        </div>
      )}

      {loading && !data && <DashboardLoading />}
      {error && <ErrorState title="Dashboard data could not be fully loaded" message={error.message} />}
      {!loading && !error && !data && (
        <EmptyState title="No dataset is available" description="The backend returned no dashboard data." />
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
            <StatCard label="Facilities" value={uniqueCount(risks.map((risk) => ({ id: risk.facility_id })))} detail="Represented in stockout risk records" icon={Boxes} tone="navy" />
            <StatCard label="Medicines" value={uniqueCount(risks.map((risk) => ({ id: risk.medicine_id })))} detail="Represented in stockout risk records" icon={PackageSearch} tone="teal" />
            <StatCard label="Critical stockout risks" value={criticalCount} detail="Current risk classification" icon={AlertTriangle} tone="rose" />
            <StatCard label="High stockout risks" value={highCount} detail="Current risk classification" icon={Activity} tone="amber" />
            <StatCard
              label="Projected network service level"
              value={validServiceLevel ? `${(serviceLevel * 100).toFixed(2)}%` : '—'}
              detail={
                validServiceLevel
                  ? 'After global MILP optimization · 14-day horizon'
                  : data.optimization
                    ? `Not shown · optimizer status: ${data.optimization.solver_status}`
                    : data.optimizationError?.message ?? 'Optimizer result unavailable'
              }
              icon={Activity}
              tone="teal"
            />
          </div>

          <div className="grid gap-4 xl:grid-cols-5">
            <SectionCard
              title="Stockout risk distribution"
              description="Filtered facility–medicine records by current risk level."
              className="xl:col-span-2"
            >
              {filteredRisks.length === 0 ? (
                <EmptyState title="No risk records match these filters" description="Adjust the selected facility, medicine, or risk level." />
              ) : (
                <div className="h-64">
                  <ResponsiveContainer width="100%" height="100%">
                    <PieChart>
                      <Pie data={riskDistribution} dataKey="count" nameKey="name" innerRadius={56} outerRadius={88} paddingAngle={3}>
                        {riskDistribution.map((entry) => <Cell key={entry.level} fill={riskColors[entry.level]} />)}
                      </Pie>
                      <Tooltip />
                    </PieChart>
                  </ResponsiveContainer>
                  <div className="flex flex-wrap justify-center gap-x-4 gap-y-2">
                    {riskDistribution.map((entry) => (
                      <span key={entry.level} className="inline-flex items-center gap-1.5 text-xs text-slate-600">
                        <span className="h-2 w-2 rounded-full" style={{ backgroundColor: riskColors[entry.level] }} />
                        {entry.name}: {entry.count}
                      </span>
                    ))}
                    <span className="basis-full text-center text-[11px] text-slate-400">
                      {filteredRisks.filter((risk) => risk.risk_level === 'insufficient_data').length} records have insufficient data and are excluded from this chart.
                    </span>
                  </div>
                </div>
              )}
            </SectionCard>

            <SectionCard
              title="Critical and high stockout alerts"
              description="Current or post-inbound projected risk; open an alert for stockout details."
              className="xl:col-span-3"
            >
              {alerts.length === 0 ? (
                <EmptyState title="No critical or high alerts" description="No matching facility–medicine records have critical or high current/projected risk." />
              ) : (
                <div className="divide-y divide-slate-100">
                  {alerts.map((risk) => (
                    <Link
                      key={`${risk.facility_id}-${risk.medicine_id}`}
                      to="/stockouts"
                      className="flex flex-col gap-3 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-center sm:justify-between"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-semibold text-slate-800">{risk.medicine_name}</p>
                        <p className="mt-1 text-xs text-slate-500">{risk.facility_name} · {formatQuantity(risk.usable_stock, risk.quantity_unit)} usable</p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge status={risk.risk_level === 'critical' ? 'critical' : risk.risk_level === 'high' ? 'high' : 'medium'} label={`Current ${risk.risk_level.replaceAll('_', ' ')}`} />
                        {risk.projected_risk_level_after_confirmed_inbound !== risk.risk_level && (
                          <StatusBadge
                            status={risk.projected_risk_level_after_confirmed_inbound === 'critical' ? 'critical' : risk.projected_risk_level_after_confirmed_inbound === 'high' ? 'high' : risk.projected_risk_level_after_confirmed_inbound === 'low' ? 'low' : 'medium'}
                            label={`After inbound ${risk.projected_risk_level_after_confirmed_inbound.replaceAll('_', ' ')}`}
                          />
                        )}
                        <span className="inline-flex items-center gap-1 text-xs text-slate-500">
                          <CalendarClock size={13} />
                          {risk.estimated_days_of_stock === null
                            ? formatDate(risk.estimated_stockout_date)
                            : `${risk.estimated_days_of_stock.toFixed(1)} days of stock · ${formatDate(risk.estimated_stockout_date)}`}
                        </span>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </SectionCard>
          </div>

          <SectionCard
            title="Inventory health"
            description="Facility–medicine positions remain unit-specific. Projected availability is a forecast, not physical stock."
          >
            {filteredInventory.length === 0 ? (
              <EmptyState title="No inventory positions match these filters" description="The selected filters returned no inventory-position records." />
            ) : (
              <DataTable
                columns={inventoryColumns}
                rows={filteredInventory.slice(0, 12)}
                rowKey={(row) => `${row.facility_id}-${row.medicine_id}`}
              />
            )}
            {filteredInventory.length > 12 && <p className="mt-3 text-xs text-slate-400">Showing 12 of {filteredInventory.length} matching positions.</p>}
          </SectionCard>

          <SectionCard
            title="Expiry intelligence"
            description="Batch-level alerts through 30 days. Quantities are unreserved and retain their medicine-specific unit."
          >
            <div className="mb-5 grid gap-3 sm:grid-cols-3">
              <div className="rounded-md bg-rose-50 p-3">
                <p className="text-xs font-medium text-rose-700">Expired batches</p>
                <p className="mt-1 text-xl font-semibold text-rose-900">{expiredCount}</p>
              </div>
              <div className="rounded-md bg-amber-50 p-3">
                <p className="text-xs font-medium text-amber-700">Expiring within 7 days</p>
                <p className="mt-1 text-xl font-semibold text-amber-900">{within7Count}</p>
              </div>
              <div className="rounded-md bg-[#edf7f5] p-3">
                <p className="text-xs font-medium text-[#197c79]">Expiring within 30 days</p>
                <p className="mt-1 text-xl font-semibold text-[#145e5b]">{within30Count}</p>
              </div>
            </div>
            {expiryRows.length === 0 ? (
              <EmptyState title="No expiry alerts in the selected range" description="There are no expired or next-30-day batch records matching the selected facility and medicine." />
            ) : (
              <DataTable
                columns={expiryColumns}
                rows={expiryRows}
                rowKey={(row) => row.batch_id}
              />
            )}
          </SectionCard>
        </>
      )}
    </div>
  )
}
