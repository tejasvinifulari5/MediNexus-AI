import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDownLeft,
  ArrowUpRight,
  Check,
  CircleAlert,
  ClipboardCheck,
  Clock3,
  RefreshCw,
  ShieldAlert,
  X,
} from 'lucide-react'
import { useOutletContext } from 'react-router-dom'
import type { ApiLayoutContext } from '../components/AppLayout'
import {
  getTransferOperator,
  generateTransferProposals,
  getTransferProposal,
  getTransferProposalAudit,
  getTransferProposals,
  reviewTransferProposal,
} from '../lib/api'
import { runForCurrentSession, type AuthRouteScope, type AuthSessionSnapshot } from '../lib/authSession'
import type {
  TransferProposalAuditRecord,
  TransferProposalAuditResponse,
  TransferProposalDetailResponse,
  TransferProposalListResponse,
  TransferProposalRecord,
  TransferProposalStatus,
} from '../types/api'
import { EmptyState, ErrorState } from '../components/States'
import { ExplorerLoadingState } from '../components/ExplorerLoadingState'
import { PageHeader } from '../components/PageHeader'
import { RecordDetailPanel } from '../components/RecordDetailPanel'
import { SectionCard } from '../components/SectionCard'
import { StatCard } from '../components/StatCard'

type ReviewDecision = 'approve' | 'reject'
type SortOrder = 'newest' | 'quantity' | 'expiry' | 'receiver_need'

const statusLabels: Record<TransferProposalStatus, string> = {
  pending_review: 'Pending review',
  approved: 'Approved',
  rejected: 'Rejected',
  stale: 'Stale',
  superseded: 'Superseded',
}

function errorMessage(reason: unknown) {
  if (typeof reason === 'object' && reason !== null && 'message' in reason && typeof reason.message === 'string') {
    return reason.message
  }
  if (reason instanceof Error) return reason.message
  return 'The transfer approval request could not be completed.'
}

function formatDate(value: string | null | undefined) {
  if (!value) return 'Not available'
  const date = new Date(`${value.slice(0, 10)}T00:00:00`)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}

function formatTimestamp(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Not available'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function formatQuantity(value: number, unit: string) {
  return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(value)} ${unit}`
}

function statusStyle(status: TransferProposalStatus) {
  if (status === 'approved') return 'border-emerald-200 bg-emerald-50 text-emerald-800'
  if (status === 'rejected') return 'border-rose-200 bg-rose-50 text-rose-800'
  if (status === 'stale' || status === 'superseded') return 'border-amber-200 bg-amber-50 text-amber-900'
  return 'border-sky-200 bg-sky-50 text-sky-800'
}

function StatusPill({ status }: { status: TransferProposalStatus }) {
  return (
    <span className={`inline-flex whitespace-nowrap rounded-full border px-2.5 py-1 text-[11px] font-semibold ${statusStyle(status)}`}>
      {statusLabels[status]}
    </span>
  )
}

function EvidenceMetric({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0 rounded-md border border-slate-100 bg-slate-50 p-3">
      <dt className="text-[11px] font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-1.5 break-words text-sm font-semibold text-[#102b3a]">{value}</dd>
    </div>
  )
}

function AuditEvent({ event }: { event: TransferProposalAuditRecord }) {
  return (
    <li className="relative border-l border-slate-200 pb-5 pl-5 last:border-l-transparent last:pb-0">
      <span className="absolute -left-[5px] top-1 h-2.5 w-2.5 rounded-full border-2 border-white bg-[#197c79]" />
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-sm font-semibold text-[#102b3a]">
          {event.previous_status ? `${statusLabels[event.previous_status]} → ` : ''}
          {statusLabels[event.new_status]}
        </p>
        <span className="text-xs text-slate-500">{formatTimestamp(event.recorded_at)}</span>
      </div>
      <p className="mt-1 text-xs text-slate-600">Operator identifier: {event.operator_identifier}</p>
      <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-5 text-slate-700">{event.reason}</p>
    </li>
  )
}

export function TransferApprovalsPage() {
  const {
    apiStatus,
    datasetId,
    refreshStatus,
    operatorToken,
    replaceOperatorToken,
    operatorIdentity,
    setOperatorIdentity,
    authSessionGeneration,
    invalidateAuthSession,
    createAuthRouteScope,
  } = useOutletContext<ApiLayoutContext>()
  const routeScopeRef = useRef<AuthRouteScope | null>(null)
  const [data, setData] = useState<TransferProposalListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [generating, setGenerating] = useState(false)
  const [verifyingOperator, setVerifyingOperator] = useState(false)
  const [authError, setAuthError] = useState<string | null>(null)
  const [proposalSearch, setProposalSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<'all' | TransferProposalStatus>('all')
  const [sortOrder, setSortOrder] = useState<SortOrder>('newest')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<TransferProposalDetailResponse | null>(null)
  const [audit, setAudit] = useState<TransferProposalAuditResponse | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [reviewNote, setReviewNote] = useState('')
  const [confirmDecision, setConfirmDecision] = useState<ReviewDecision | null>(null)
  const [submittingDecision, setSubmittingDecision] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  useEffect(() => {
    const routeScope = createAuthRouteScope()
    routeScopeRef.current = routeScope
    return () => {
      routeScope.dispose()
      if (routeScopeRef.current === routeScope) routeScopeRef.current = null
    }
  }, [createAuthRouteScope])

  const loadProposals = useCallback(async (
    selectedDatasetId: string,
    token: string,
    session: AuthSessionSnapshot,
    isRefresh = false,
  ) => {
    if (!session.isCurrent()) return
    if (!token.trim()) {
      setError('Verify a local operator token to load proposals.')
      setLoading(false)
      setRefreshing(false)
      return
    }
    if (isRefresh) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const response = await runForCurrentSession(
        session,
        () => getTransferProposals(selectedDatasetId, token),
      )
      if (response !== undefined && session.isCurrent()) setData(response)
    } catch (reason) {
      if (session.isCurrent()) setError(errorMessage(reason))
    } finally {
      if (session.isCurrent()) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [])

  const loadSelected = useCallback(async (
    proposalId: string,
    token: string,
    session: AuthSessionSnapshot,
  ) => {
    if (!session.isCurrent()) return
    if (!token.trim()) {
      setDetailError('Verify a local operator token to load proposal details.')
      setDetailLoading(false)
      return
    }
    setDetailLoading(true)
    setDetailError(null)
    try {
      const [proposalResponse, auditResponse] = await Promise.all([
        runForCurrentSession(session, () => getTransferProposal(proposalId, token)),
        runForCurrentSession(session, () => getTransferProposalAudit(proposalId, token)),
      ])
      if (
        proposalResponse !== undefined
        && auditResponse !== undefined
        && session.isCurrent()
      ) {
        setDetail(proposalResponse)
        setAudit(auditResponse)
      }
    } catch (reason) {
      if (session.isCurrent()) setDetailError(errorMessage(reason))
    } finally {
      if (session.isCurrent()) setDetailLoading(false)
    }
  }, [])

  const captureAuthSession = () => routeScopeRef.current?.capture() ?? null

  useEffect(() => {
    const session = captureAuthSession()
    if (datasetId && operatorIdentity && operatorToken.trim() && session) {
      void loadProposals(datasetId, operatorToken, session)
    } else {
      setData(null)
      setSelectedId(null)
      setDetail(null)
      setAudit(null)
      setError(null)
      setDetailError(null)
      setLoading(false)
    }
  }, [
    authSessionGeneration,
    datasetId,
    loadProposals,
    operatorIdentity,
    operatorToken,
  ])

  const clearProtectedProposalState = () => {
    setData(null)
    setLoading(false)
    setRefreshing(false)
    setDetailLoading(false)
    setSubmittingDecision(false)
    setGenerating(false)
    setSelectedId(null)
    setDetail(null)
    setAudit(null)
    setError(null)
    setDetailError(null)
    setActionError(null)
    setNotice(null)
    setReviewNote('')
    setConfirmDecision(null)
  }

  const proposals = data?.proposals ?? []
  const counts = useMemo(() => ({
    pending: proposals.filter((proposal) => proposal.status === 'pending_review').length,
    approved: proposals.filter((proposal) => proposal.status === 'approved').length,
    rejected: proposals.filter((proposal) => proposal.status === 'rejected').length,
    stale: proposals.filter((proposal) => proposal.status === 'stale' || proposal.status === 'superseded').length,
  }), [proposals])

  const filteredProposals = useMemo(() => {
    const query = proposalSearch.trim().toLocaleLowerCase()
    const result = proposals.filter((proposal) => {
      const item = proposal.recommendation
      const matchesSearch = `${item.donor_facility_name} ${item.receiver_facility_name} ${item.medicine_name} ${item.source_batch_code} ${item.source_batch_id} ${item.route_id}`
        .toLocaleLowerCase()
        .includes(query)
      return matchesSearch && (statusFilter === 'all' || proposal.status === statusFilter)
    })
    return result.sort((left, right) => {
      if (sortOrder === 'quantity') {
        return right.recommendation.allocated_quantity - left.recommendation.allocated_quantity
      }
      if (sortOrder === 'receiver_need') {
        return right.recommendation.receiver_shortage_addressed - left.recommendation.receiver_shortage_addressed
      }
      if (sortOrder === 'expiry') {
        return left.batch_expiry_date.localeCompare(right.batch_expiry_date)
      }
      return right.generated_at.localeCompare(left.generated_at)
    })
  }, [proposalSearch, proposals, sortOrder, statusFilter])

  const openDetail = (proposalId: string) => {
    const session = captureAuthSession()
    if (!operatorIdentity || !operatorToken.trim() || !session?.isCurrent()) return
    setSelectedId(proposalId)
    setDetail(null)
    setAudit(null)
    setReviewNote('')
    setConfirmDecision(null)
    setActionError(null)
    void loadSelected(proposalId, operatorToken, session)
  }

  const refreshPage = async () => {
    const session = captureAuthSession()
    if (!session?.isCurrent()) return
    await refreshStatus()
    if (!session.isCurrent()) return
    if (datasetId && operatorIdentity && operatorToken.trim()) {
      await loadProposals(datasetId, operatorToken, session, true)
      if (session.isCurrent() && selectedId) {
        await loadSelected(selectedId, operatorToken, session)
      }
    }
  }

  const verifyOperator = async () => {
    if (!operatorToken.trim()) return
    const generation = invalidateAuthSession()
    const session = captureAuthSession()
    if (!session || session.generation !== generation) return
    setVerifyingOperator(true)
    setOperatorIdentity(null)
    clearProtectedProposalState()
    setAuthError(null)
    try {
      const identity = await runForCurrentSession(
        session,
        () => getTransferOperator(operatorToken),
      )
      if (identity !== undefined && session.isCurrent()) setOperatorIdentity(identity)
    } catch (reason) {
      if (session.isCurrent()) setAuthError(errorMessage(reason))
    } finally {
      if (session.isCurrent()) setVerifyingOperator(false)
    }
  }

  const clearOperatorToken = () => {
    replaceOperatorToken('')
    setAuthError(null)
    setVerifyingOperator(false)
    clearProtectedProposalState()
  }

  const generate = async () => {
    const session = captureAuthSession()
    if (!datasetId || !operatorIdentity || !operatorToken.trim() || !session?.isCurrent()) return
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const response = await runForCurrentSession(session, () => generateTransferProposals({
        dataset_id: datasetId,
      }, operatorToken))
      if (response === undefined || !session.isCurrent()) return
      setData({
        dataset_id: response.dataset_id,
        is_synthetic: response.is_synthetic,
        proposals: response.proposals,
      })
      setNotice(response.already_generated
        ? 'This optimizer run was already recorded; existing proposals are shown.'
        : `${response.proposals.filter((proposal) => proposal.optimizer_run_id === response.optimizer_run.optimizer_run_id).length} proposal(s) generated from the optimizer result.`)
      if (selectedId && session.isCurrent()) {
        await loadSelected(selectedId, operatorToken, session)
      }
    } catch (reason) {
      if (session.isCurrent()) setError(errorMessage(reason))
    } finally {
      if (session.isCurrent()) setGenerating(false)
    }
  }

  const confirmReview = async () => {
    const session = captureAuthSession()
    if (
      !selectedId
      || !detail
      || !confirmDecision
      || !operatorIdentity
      || !operatorToken.trim()
      || !session?.isCurrent()
    ) return
    setSubmittingDecision(true)
    setActionError(null)
    try {
      const response = await runForCurrentSession(session, () => reviewTransferProposal(
        selectedId,
        confirmDecision,
        { reason: reviewNote.trim() },
        operatorToken,
      ))
      if (response === undefined || !session.isCurrent()) return
      setDetail(response)
      const updatedAudit = await runForCurrentSession(
        session,
        () => getTransferProposalAudit(selectedId, operatorToken),
      )
      if (updatedAudit === undefined || !session.isCurrent()) return
      setAudit(updatedAudit)
      if (datasetId && session.isCurrent()) {
        await loadProposals(datasetId, operatorToken, session, true)
      }
      if (!session.isCurrent()) return
      setNotice(`The proposal was ${confirmDecision === 'approve' ? 'approved' : 'rejected'} as a review record only.`)
      setConfirmDecision(null)
      setReviewNote('')
    } catch (reason) {
      if (!session.isCurrent()) return
      setActionError(errorMessage(reason))
      if (datasetId) await loadProposals(datasetId, operatorToken, session, true)
      if (!session.isCurrent()) return
      await loadSelected(selectedId, operatorToken, session)
      if (!session.isCurrent()) return
      setConfirmDecision(null)
    } finally {
      if (session.isCurrent()) setSubmittingDecision(false)
    }
  }

  const selected = detail?.proposal
  const optimizer = detail?.optimizer_run.optimizer_response
  const selectedRecommendation = selected?.recommendation

  return (
    <div className="mx-auto max-w-[1480px] space-y-6">
      <PageHeader
        title="Transfer Approvals"
        description="Review optimizer-selected transfer proposals against their saved evidence. Approval records a decision; it does not dispatch stock."
        actions={(
          <button
            type="button"
            onClick={() => void refreshPage()}
            disabled={refreshing || loading || !datasetId}
            className="inline-flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 shadow-sm hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
            Refresh
          </button>
        )}
      />

      <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm font-medium leading-6 text-amber-950">
        Approval records an operator decision only. It does not execute a physical medicine transfer or change inventory.
      </div>

      {data && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-md border border-slate-200 bg-white px-4 py-3 text-xs text-slate-600">
          <span className="font-medium text-slate-700">Dataset: {data.dataset_id}</span>
          <span className={`rounded-full px-2 py-1 font-semibold ${data.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
            {data.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
          </span>
          <span>Proposal reads and decisions require local bearer-token authentication; identity and role are resolved by the backend.</span>
        </div>
      )}

      {!datasetId && apiStatus === 'checking' && <ExplorerLoadingState />}
      {!datasetId && apiStatus === 'connected' && !loading && (
        <EmptyState title="No dataset available" description="Generate or restore a dataset before reviewing transfer proposals." />
      )}
      {!datasetId && apiStatus === 'unavailable' && (
        <div className="space-y-3">
          <ErrorState title="The supply API is unavailable" message="A dataset could not be loaded. Check the backend connection and retry." />
          <button type="button" onClick={() => void refreshStatus()} className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956]">
            Retry API connection
          </button>
        </div>
      )}

      {loading && !data && <ExplorerLoadingState />}
      <SectionCard
        title="Local operator authentication"
        description="Use a server-configured operator or supervisor token. The token stays in page memory and is never saved in browser storage."
      >
        <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto_auto] md:items-end">
          <label className="text-xs font-medium text-slate-600">
            Local bearer token
            <input
              type="password"
              value={operatorToken}
              onChange={(event) => {
                replaceOperatorToken(event.target.value)
                setVerifyingOperator(false)
                clearProtectedProposalState()
                setAuthError(null)
              }}
              maxLength={512}
              autoComplete="off"
              spellCheck={false}
              placeholder="Enter a server-configured access token"
              aria-label="Local proposal review bearer token"
              className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2.5 text-sm font-normal text-slate-700"
            />
          </label>
          <button
            type="button"
            onClick={() => void verifyOperator()}
            disabled={verifyingOperator || !operatorToken.trim()}
            className="inline-flex min-h-10 items-center justify-center gap-2 rounded-md border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {verifyingOperator ? 'Verifying…' : 'Verify token'}
          </button>
          <button
            type="button"
            onClick={clearOperatorToken}
            disabled={!operatorToken && !operatorIdentity}
            className="inline-flex min-h-10 items-center justify-center rounded-md border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-60"
          >
            Clear token
          </button>
          {operatorIdentity && (
            <p role="status" className="text-sm font-medium text-emerald-800 md:col-span-3">
              Verified as {operatorIdentity.operator_identifier} · {operatorIdentity.role}
            </p>
          )}
          {authError && (
            <p role="alert" className="text-sm text-rose-800 md:col-span-3">
              {authError}
            </p>
          )}
        </div>
      </SectionCard>

      {error && (
        <div className="space-y-3">
          <ErrorState title="Transfer proposals could not be loaded" message={error} />
          <button
            type="button"
            onClick={() => {
              const session = captureAuthSession()
              if (datasetId && operatorIdentity && session) {
                void loadProposals(datasetId, operatorToken, session)
              }
            }}
            disabled={!datasetId || !operatorIdentity || !operatorToken.trim()}
            className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
          >
            Retry
          </button>
        </div>
      )}

      {!data && !loading && !error && !operatorIdentity && (
        <EmptyState
          title="Operator verification required"
          description="Verify a local operator token to load proposal lists, details, and audit history."
        />
      )}

      {notice && (
        <p role="status" className="rounded-md border border-teal-200 bg-teal-50 px-4 py-3 text-sm text-teal-900">{notice}</p>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard label="Pending review" value={counts.pending} detail="Optimizer proposals awaiting an operator decision" icon={Clock3} tone="amber" />
            <StatCard label="Approved records" value={counts.approved} detail="Approval is recorded; no transfer is executed" icon={Check} tone="teal" />
            <StatCard label="Rejected records" value={counts.rejected} detail="Operator decisions retained in the audit history" icon={X} tone="rose" />
            <StatCard label="Stale / superseded" value={counts.stale} detail="No longer eligible for review against the current optimizer snapshot" icon={ShieldAlert} tone="navy" />
          </div>

          <SectionCard
            title="Generate optimizer proposals"
            description="The backend runs the existing global optimizer. Quantities are taken only from its selected transfers; this action does not reserve stock."
          >
            <div className="flex flex-wrap items-center justify-between gap-4">
              <p className="text-sm text-slate-600">Recommendations are generated by the existing optimizer, not entered manually.</p>
              <button
                type="button"
                onClick={() => void generate()}
                disabled={generating || !datasetId || !operatorIdentity || !operatorToken.trim()}
                className="inline-flex min-h-10 items-center justify-center gap-2 rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-60"
              >
                <ClipboardCheck size={16} className={generating ? 'animate-pulse' : ''} />
                {generating ? 'Running optimizer…' : 'Generate proposals'}
              </button>
            </div>
          </SectionCard>

          {error && <ErrorState title="The last request failed" message={error} />}

          <SectionCard
            title="Proposal queue"
            description="Search facility, medicine, batch or route. Select a proposal to inspect the saved optimizer response and audit trail."
            actions={<span className="text-xs text-slate-500">{filteredProposals.length} of {proposals.length} proposals</span>}
          >
            <div className="mb-4 grid gap-3 md:grid-cols-[minmax(0,1fr)_200px_220px]">
              <label className="text-xs font-medium text-slate-600">
                Search
                <input
                  type="search"
                  value={proposalSearch}
                  onChange={(event) => setProposalSearch(event.target.value)}
                  placeholder="Facility, medicine, batch or route"
                  className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700"
                />
              </label>
              <label className="text-xs font-medium text-slate-600">
                Status
                <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as 'all' | TransferProposalStatus)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="all">All statuses</option>
                  <option value="pending_review">Pending review</option>
                  <option value="approved">Approved</option>
                  <option value="rejected">Rejected</option>
                  <option value="stale">Stale</option>
                  <option value="superseded">Superseded</option>
                </select>
              </label>
              <label className="text-xs font-medium text-slate-600">
                Sort by
                <select value={sortOrder} onChange={(event) => setSortOrder(event.target.value as SortOrder)} className="mt-2 block w-full rounded-md border border-slate-200 bg-white px-3 py-2 text-sm text-slate-700">
                  <option value="newest">Newest first</option>
                  <option value="quantity">Suggested quantity</option>
                  <option value="receiver_need">Receiver shortage addressed</option>
                  <option value="expiry">Earliest batch expiry</option>
                </select>
              </label>
            </div>

            {proposals.length === 0 ? (
              <EmptyState title="No proposals recorded" description="Run the global optimizer to create reviewable proposals from its selected transfers." />
            ) : filteredProposals.length === 0 ? (
              <EmptyState title="No proposals match" description="Change or clear the search and status filter." />
            ) : (
              <ul className="divide-y divide-slate-100">
                {filteredProposals.map((proposal) => (
                  <ProposalListItem key={proposal.proposal_id} proposal={proposal} onOpen={openDetail} />
                ))}
              </ul>
            )}
          </SectionCard>
        </>
      )}

      {selectedId && (
        <RecordDetailPanel
          title={selectedRecommendation
            ? `${selectedRecommendation.donor_facility_name} → ${selectedRecommendation.receiver_facility_name}`
            : 'Transfer proposal'}
          subtitle={selectedRecommendation
            ? `${selectedRecommendation.medicine_name} · ${selectedRecommendation.quantity_unit}`
            : 'Saved optimizer evidence and operator history'}
          onClose={() => {
            setSelectedId(null)
            setDetail(null)
            setAudit(null)
            setConfirmDecision(null)
          }}
        >
          {detailLoading && !detail && <ExplorerLoadingState />}
          {detailError && (
            <div className="space-y-3">
              <ErrorState title="Proposal details could not be loaded" message={detailError} />
              <button
                type="button"
                onClick={() => {
                  const session = captureAuthSession()
                  if (session) void loadSelected(selectedId, operatorToken, session)
                }}
                className="rounded-md bg-[#176a66] px-4 py-2 text-sm font-semibold text-white"
              >
                Retry
              </button>
            </div>
          )}
          {detail && selected && selectedRecommendation && optimizer && (
            <div className="space-y-6">
              <div className="flex flex-wrap items-center gap-2">
                <StatusPill status={selected.status} />
                <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${detail.optimizer_run.is_synthetic ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
                  {detail.optimizer_run.is_synthetic ? 'Synthetic data' : 'Operational dataset'}
                </span>
                <span className="text-xs text-slate-500">Optimizer: {optimizer.solver_status}</span>
              </div>
              {actionError && <ErrorState title="Review was not recorded" message={actionError} />}

              <section>
                <h3 className="mb-3 text-sm font-semibold text-[#102b3a]">Proposal snapshot</h3>
                <dl className="grid gap-2 sm:grid-cols-2">
                  <EvidenceMetric label="Donor facility" value={selectedRecommendation.donor_facility_name} />
                  <EvidenceMetric label="Receiving facility" value={selectedRecommendation.receiver_facility_name} />
                  <EvidenceMetric label="Medicine" value={`${selectedRecommendation.medicine_name} · ${selectedRecommendation.quantity_unit}`} />
                  <EvidenceMetric label="Batch" value={`${selectedRecommendation.source_batch_code} (${selectedRecommendation.source_batch_id})`} />
                  <EvidenceMetric label="Optimizer-selected quantity" value={formatQuantity(selectedRecommendation.allocated_quantity, selectedRecommendation.quantity_unit)} />
                  <EvidenceMetric label="Batch expiry" value={formatDate(selected.batch_expiry_date)} />
                  <EvidenceMetric label="Estimated arrival" value={formatDate(selectedRecommendation.expected_arrival_date)} />
                  <EvidenceMetric label="Route / travel time" value={`${selectedRecommendation.route_id} · ${selectedRecommendation.travel_time_hours} hours`} />
                  <EvidenceMetric label="Transportation cost estimate" value={selectedRecommendation.transportation_cost} />
                  <EvidenceMetric label="Donor safety stock retained" value={formatQuantity(selectedRecommendation.donor_safety_stock_retained, selectedRecommendation.quantity_unit)} />
                  <EvidenceMetric label="Donor stock remaining" value={formatQuantity(selectedRecommendation.donor_stock_remaining, selectedRecommendation.quantity_unit)} />
                  <EvidenceMetric label="Receiver shortage addressed" value={formatQuantity(selectedRecommendation.receiver_shortage_addressed, selectedRecommendation.quantity_unit)} />
                  <EvidenceMetric label="Generated by" value={selected.generated_by} />
                  <EvidenceMetric label="Generated at" value={formatTimestamp(selected.generated_at)} />
                </dl>
                <p className="mt-3 rounded-md border border-teal-100 bg-teal-50 p-3 text-sm leading-5 text-teal-950">{selectedRecommendation.explanation}</p>
              </section>

              <section>
                <h3 className="mb-2 text-sm font-semibold text-[#102b3a]">Optimizer evidence</h3>
                <p className="text-sm leading-5 text-slate-700">{optimizer.solver_message}</p>
                <dl className="mt-3 grid gap-2 sm:grid-cols-2">
                  <EvidenceMetric label="Optimizer run" value={selected.optimizer_run_id} />
                  <EvidenceMetric label="Dataset" value={selected.dataset_id} />
                  <EvidenceMetric label="Source snapshot fingerprint" value={selected.source_snapshot_hash} />
                  <EvidenceMetric label="Network service level" value={`${(optimizer.network_metrics.network_service_level * 100).toFixed(1)}%`} />
                  <EvidenceMetric label="Network transport cost estimate" value={optimizer.network_metrics.transportation_cost} />
                  {optimizer.objective_value !== null && <EvidenceMetric label="Optimizer objective value" value={optimizer.objective_value} />}
                </dl>
                {optimizer.baseline_comparison.length > 0 && (
                  <div className="mt-4 space-y-2">
                    <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Returned strategy comparison</h4>
                    {optimizer.baseline_comparison.map((strategy) => (
                      <div key={strategy.strategy} className="flex flex-wrap justify-between gap-2 rounded-md border border-slate-100 px-3 py-2 text-xs">
                        <span className="font-medium text-slate-700">{strategy.strategy}</span>
                        <span className="text-slate-600">Service level: {(strategy.network_service_level * 100).toFixed(1)}% · Transport estimate: {strategy.transportation_cost}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {(optimizer.assumptions.length > 0 || optimizer.limitations.length > 0) && (
                <section className="grid gap-4 sm:grid-cols-2">
                  {optimizer.assumptions.length > 0 && <EvidenceList title="Optimizer assumptions" items={optimizer.assumptions} />}
                  {optimizer.limitations.length > 0 && <EvidenceList title="Optimizer limitations" items={optimizer.limitations} />}
                </section>
              )}

              {selected.status === 'pending_review' && (
                <section className="space-y-3 rounded-md border border-slate-200 p-4">
                  <h3 className="text-sm font-semibold text-[#102b3a]">Operator review</h3>
                  <label className="block text-xs font-medium text-slate-600">
                    Review note (required)
                    <textarea
                      value={reviewNote}
                      onChange={(event) => setReviewNote(event.target.value)}
                      maxLength={1000}
                      rows={3}
                      placeholder="Record the reason for this decision"
                      className="mt-2 block w-full resize-y rounded-md border border-slate-200 bg-white px-3 py-2 text-sm font-normal text-slate-700"
                    />
                  </label>
                  <div className="flex flex-wrap gap-2">
                    <button
                      type="button"
                      onClick={() => setConfirmDecision('approve')}
                      disabled={!operatorIdentity || !operatorToken.trim() || !reviewNote.trim() || submittingDecision || detailLoading}
                      className="inline-flex items-center gap-2 rounded-md bg-[#176a66] px-3 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <Check size={15} /> Approve record
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDecision('reject')}
                      disabled={!operatorIdentity || !operatorToken.trim() || !reviewNote.trim() || submittingDecision || detailLoading}
                      className="inline-flex items-center gap-2 rounded-md border border-rose-200 bg-white px-3 py-2 text-sm font-semibold text-rose-800 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <X size={15} /> Reject record
                    </button>
                  </div>
                  {!operatorIdentity && <p className="text-xs text-amber-800">Verify a configured operator token before recording a decision.</p>}
                </section>
              )}

              {selected.status !== 'pending_review' && (
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
                  This proposal is in a final review state. Review actions cannot be repeated or reversed.
                </div>
              )}

              <section>
                <h3 className="mb-3 text-sm font-semibold text-[#102b3a]">Audit history</h3>
                {detailLoading && <p className="text-xs text-slate-500">Refreshing audit records…</p>}
                {!audit || audit.history.length === 0 ? (
                  <p className="text-sm text-slate-500">No audit records were returned for this proposal.</p>
                ) : (
                  <ol className="ml-1">{audit.history.map((event) => <AuditEvent key={event.audit_id} event={event} />)}</ol>
                )}
              </section>

              <p className="rounded-md border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-950">
                This approval workflow stores a human review decision only. It cannot reserve inventory, create a transfer order, or cause physical medicine movement.
              </p>
            </div>
          )}

          {confirmDecision && detail && (
            <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/40 p-4">
              <section role="alertdialog" aria-modal="true" aria-labelledby="confirm-review-title" className="w-full max-w-md rounded-lg border border-slate-200 bg-white p-5 shadow-xl">
                <div className="flex items-start gap-3">
                  <CircleAlert className="mt-0.5 shrink-0 text-amber-700" size={20} />
                  <div>
                    <h3 id="confirm-review-title" className="font-semibold text-[#102b3a]">
                      Confirm {confirmDecision === 'approve' ? 'approval' : 'rejection'} record
                    </h3>
                    <p className="mt-2 text-sm leading-5 text-slate-600">
                      This records the operator decision only. It will not execute a physical transfer or change inventory.
                    </p>
                  </div>
                </div>
                <div className="mt-5 flex justify-end gap-2">
                  <button type="button" onClick={() => setConfirmDecision(null)} disabled={submittingDecision} className="rounded-md border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">
                    Cancel
                  </button>
                  <button type="button" onClick={() => void confirmReview()} disabled={submittingDecision || !operatorIdentity || !operatorToken} className="rounded-md bg-[#176a66] px-3 py-2 text-sm font-semibold text-white hover:bg-[#125956] disabled:opacity-60">
                    {submittingDecision ? 'Saving…' : `Confirm ${confirmDecision}`}
                  </button>
                </div>
              </section>
            </div>
          )}
        </RecordDetailPanel>
      )}
    </div>
  )
}

function ProposalListItem({ proposal, onOpen }: { proposal: TransferProposalRecord; onOpen: (id: string) => void }) {
  const item = proposal.recommendation
  return (
    <li>
      <button
        type="button"
        onClick={() => onOpen(proposal.proposal_id)}
        aria-label={`Open ${statusLabels[proposal.status]} transfer proposal for ${item.medicine_name} from ${item.donor_facility_name} to ${item.receiver_facility_name}`}
        className="grid w-full gap-3 py-4 text-left transition hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#197c79] md:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,0.9fr)_auto] md:items-center md:px-2"
      >
        <div className="min-w-0">
          <p className="flex items-center gap-1.5 break-words text-sm font-semibold text-slate-800">
            <ArrowUpRight size={14} className="shrink-0 text-[#197c79]" />{item.donor_facility_name}
          </p>
          <p className="mt-1 flex items-center gap-1.5 break-words text-xs text-slate-500">
            <ArrowDownLeft size={13} className="shrink-0" />{item.receiver_facility_name}
          </p>
        </div>
        <div className="min-w-0">
          <p className="break-words text-sm font-medium text-slate-800">{item.medicine_name}</p>
          <p className="mt-1 break-all text-xs text-slate-500">Batch {item.source_batch_code} · Route {item.route_id}</p>
        </div>
        <div>
          <p className="text-sm font-semibold text-slate-800">{formatQuantity(item.allocated_quantity, item.quantity_unit)}</p>
          <p className="mt-1 text-xs text-slate-500">Arrives {formatDate(item.expected_arrival_date)} · Expires {formatDate(proposal.batch_expiry_date)}</p>
        </div>
        <div className="flex items-center justify-between gap-2 md:flex-col md:items-end">
          <StatusPill status={proposal.status} />
          <span className="text-xs text-slate-500">{formatTimestamp(proposal.generated_at)}</span>
        </div>
      </button>
    </li>
  )
}

function EvidenceList({ title, items }: { title: string; items: string[] }) {
  return (
    <div className="rounded-md border border-slate-200 p-3">
      <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h4>
      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-5 text-slate-700">
        {items.map((item, index) => <li key={`${title}-${index}`}>{item}</li>)}
      </ul>
    </div>
  )
}
