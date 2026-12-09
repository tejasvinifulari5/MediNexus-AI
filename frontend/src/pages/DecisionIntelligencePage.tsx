import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowUpRight,
  BrainCircuit,
  CheckCircle2,
  CircleAlert,
  Database,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
} from 'lucide-react'
import { useOutletContext } from 'react-router-dom'
import type { ApiLayoutContext } from '../components/AppLayout'
import { EmptyState, ErrorState, LoadingState } from '../components/States'
import { PageHeader } from '../components/PageHeader'
import { SectionCard } from '../components/SectionCard'
import { runForCurrentSession, type AuthRouteScope } from '../lib/authSession'
import { askDecisionQuestion } from '../lib/api'
import type {
  ApiErrorShape,
  DecisionAssistantResponse,
  DecisionEvidence,
  DecisionToolExecution,
} from '../types/api'

interface ConversationEntry {
  id: string
  question: string
  loading: boolean
  response?: DecisionAssistantResponse
  error?: string
}

const suggestedQuestions = [
  'Which medicines have the highest stockout risk?',
  'Where can we redistribute available stock?',
  'Which medicine batches need urgent attention?',
  'Which medicines need procurement planning?',
  'What happens if supplier deliveries are delayed?',
  'Explain the current network supply situation.',
]

const answerStatusStyles: Record<DecisionAssistantResponse['answer_status'], string> = {
  answered: 'border-emerald-200 bg-emerald-50 text-emerald-800',
  partial: 'border-amber-200 bg-amber-50 text-amber-800',
  insufficient_evidence: 'border-rose-200 bg-rose-50 text-rose-800',
  unsupported_question: 'border-slate-200 bg-slate-100 text-slate-700',
}

function isApiError(error: unknown): error is ApiErrorShape {
  return (
    typeof error === 'object' &&
    error !== null &&
    'message' in error &&
    typeof error.message === 'string'
  )
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return 'Not available'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') {
    return new Intl.NumberFormat(undefined, { maximumFractionDigits: 4 }).format(value)
  }
  if (typeof value === 'string') return value
  if (Array.isArray(value)) {
    return value.map((item) => displayValue(item)).join(', ') || 'None'
  }
  return JSON.stringify(value)
}

function detailLabel(value: string) {
  return value.replaceAll('_', ' ')
}

function EvidenceCard({ item }: { item: DecisionEvidence }) {
  return (
    <article
      id={item.evidence_id}
      className="scroll-mt-24 rounded-md border border-slate-200 bg-slate-50 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h4 className="text-sm font-semibold text-[#102b3a]">{item.title}</h4>
        <span className="rounded border border-slate-200 bg-white px-2 py-1 font-mono text-[10px] text-slate-500">
          {item.tool_name}
        </span>
      </div>
      <p className="mt-1 break-all font-mono text-[11px] text-slate-500">
        Source: {item.source_ref}
      </p>
      <dl className="mt-3 grid gap-2 sm:grid-cols-2">
        {Object.entries(item.details).map(([key, value]) => (
          <div key={key} className="min-w-0 rounded border border-slate-100 bg-white p-2.5">
            <dt className="text-[10px] font-medium capitalize text-slate-500">
              {detailLabel(key)}
            </dt>
            <dd className="mt-1 break-words text-xs font-medium text-slate-800">
              {displayValue(value)}
            </dd>
          </div>
        ))}
      </dl>
    </article>
  )
}

function ToolExecutionCard({ item }: { item: DecisionToolExecution }) {
  return (
    <article className="rounded-md border border-slate-200 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-mono text-xs font-semibold text-[#102b3a]">{item.tool_name}</h4>
        <span
          className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-[10px] font-semibold ${
            item.status === 'succeeded'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
              : 'border-rose-200 bg-rose-50 text-rose-700'
          }`}
        >
          {item.status === 'succeeded' ? <CheckCircle2 size={12} /> : <CircleAlert size={12} />}
          {item.status}
        </span>
      </div>
      <p className="mt-2 text-sm leading-5 text-slate-600">{item.summary}</p>
      {item.error && (
        <p className="mt-2 break-words text-xs text-rose-700" role="alert">
          {item.error}
        </p>
      )}
      {item.result && (
        <details className="mt-3">
          <summary className="cursor-pointer text-xs font-semibold text-[#197c79]">
            View returned tool result
          </summary>
          <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded bg-slate-50 p-3 text-[10px] leading-4 text-slate-700">
            {JSON.stringify(item.result, null, 2)}
          </pre>
        </details>
      )}
    </article>
  )
}

function DecisionAnswer({ response }: { response: DecisionAssistantResponse }) {
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <span
          className={`rounded-full border px-2.5 py-1 text-[11px] font-semibold ${
            answerStatusStyles[response.answer_status]
          }`}
        >
          {response.answer_status.replaceAll('_', ' ')}
        </span>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-teal-200 bg-teal-50 px-2.5 py-1 text-[11px] font-medium text-teal-800">
          <Sparkles size={12} />
          Deterministic analysis · no LLM configured
        </span>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600">
          <Database size={12} />
          {response.is_synthetic ? 'Synthetic data' : 'Dataset provenance not marked synthetic'}
        </span>
      </div>

      <SectionCard title="Situation summary">
        <p className="text-sm leading-6 text-slate-700">{response.situation_summary}</p>
        <p className="mt-3 text-[11px] text-slate-500">
          Dataset {response.dataset_id} · As of {response.as_of_date}
        </p>
      </SectionCard>

      <SectionCard
        title="Evidence and data used"
        description="Each item links to the registered service output and its source record."
      >
        {response.evidence.length > 0 ? (
          <div className="space-y-3">
            {response.evidence.map((item) => (
              <EvidenceCard key={item.evidence_id} item={item} />
            ))}
          </div>
        ) : (
          <p className="text-sm text-slate-500">No evidence records were returned.</p>
        )}
      </SectionCard>

      <SectionCard
        title="Recommended next steps"
        description="Recommendations are advisory and require human review."
      >
        {response.recommended_actions.length > 0 ? (
          <ul className="space-y-3">
            {response.recommended_actions.map((action, index) => (
              <li key={`${action.description}-${index}`} className="rounded-md border border-slate-200 p-4">
                <div className="flex items-start gap-2">
                  <ShieldCheck className="mt-0.5 shrink-0 text-[#197c79]" size={17} />
                  <div className="min-w-0">
                    <p className="text-sm leading-5 text-slate-700">{action.description}</p>
                    <p className="mt-2 text-[10px] font-semibold uppercase tracking-wide text-amber-700">
                      Human approval required
                    </p>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {action.evidence_refs.map((reference) => (
                        <a
                          key={reference}
                          href={`#${reference}`}
                          className="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-2 py-1 text-[10px] font-medium text-[#197c79] hover:bg-teal-50"
                        >
                          Evidence <ArrowUpRight size={11} />
                        </a>
                      ))}
                    </div>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-slate-500">
            No action recommendation was generated from the available evidence.
          </p>
        )}
      </SectionCard>

      <SectionCard
        title="Expected impact"
        description="Shown only when an invoked analytical service calculated a comparable metric."
      >
        {response.expected_impact.length > 0 ? (
          <div className="grid gap-3 md:grid-cols-2">
            {response.expected_impact.map((impact, index) => (
              <article
                key={`${impact.source_tool}-${impact.comparison}-${index}`}
                className="rounded-md border border-slate-200 bg-slate-50 p-4"
              >
                <p className="text-xs font-semibold text-[#102b3a]">{impact.comparison}</p>
                <p className="mt-2 text-sm text-slate-700">
                  {impact.metric}: {impact.baseline_value.toFixed(2)}{impact.unit} →{' '}
                  {impact.evaluated_value.toFixed(2)}{impact.unit}
                </p>
                <p className="mt-1 text-xs text-slate-600">
                  Change: {impact.change > 0 ? '+' : ''}{impact.change.toFixed(2)}{' '}
                  {impact.change_unit}
                </p>
                <p className="mt-2 text-[10px] text-slate-500">
                  Calculated by {impact.source_tool}
                </p>
              </article>
            ))}
          </div>
        ) : (
          <p className="text-sm text-slate-500">
            No expected-impact metric was calculated for this response.
          </p>
        )}
      </SectionCard>

      <SectionCard title="Tools used">
        {response.tools_used.length > 0 ? (
          <div className="space-y-3">
            {response.tools_used.map((tool, index) => (
              <ToolExecutionCard key={`${tool.tool_name}-${index}`} item={tool} />
            ))}
          </div>
        ) : (
          <p className="text-sm text-slate-500">No analytical tools were run.</p>
        )}
      </SectionCard>

      <SectionCard title="Limitations and approval requirements">
        <ul className="list-disc space-y-2 pl-5 text-sm leading-5 text-slate-600">
          {response.limitations.map((limitation, index) => (
            <li key={`${limitation}-${index}`}>{limitation}</li>
          ))}
        </ul>
      </SectionCard>
    </div>
  )
}

export function DecisionIntelligencePage() {
  const {
    datasetId,
    operatorToken,
    authSessionGeneration,
    createAuthRouteScope,
  } = useOutletContext<ApiLayoutContext>()
  const [question, setQuestion] = useState('')
  const [conversation, setConversation] = useState<ConversationEntry[]>([])
  const routeScopeRef = useRef<AuthRouteScope | null>(null)
  const isLoading = conversation.some((entry) => entry.loading)

  useEffect(() => {
    const scope = createAuthRouteScope()
    routeScopeRef.current = scope
    return () => {
      scope.dispose()
      if (routeScopeRef.current === scope) routeScopeRef.current = null
    }
  }, [createAuthRouteScope])

  useEffect(() => {
    setConversation((items) =>
      items.map((item) =>
        item.loading
          ? {
              ...item,
              loading: false,
              error: 'Authentication changed. Resubmit your question.',
            }
          : item,
      ),
    )
  }, [authSessionGeneration])

  const updateEntry = (id: string, update: Partial<ConversationEntry>) => {
    setConversation((items) =>
      items.map((item) => (item.id === id ? { ...item, ...update } : item)),
    )
  }

  const ask = async (value: string, existingId?: string) => {
    const trimmed = value.trim()
    if (!trimmed || isLoading) return

    const session = routeScopeRef.current?.capture()
    if (!session) return

    const id = existingId ?? globalThis.crypto.randomUUID()
    if (existingId) {
      updateEntry(id, { loading: true, response: undefined, error: undefined })
    } else {
      setConversation((items) => [
        ...items,
        { id, question: trimmed, loading: true },
      ])
    }

    try {
      const response = await runForCurrentSession(session, () =>
        askDecisionQuestion(
          {
            question: trimmed,
            ...(datasetId ? { dataset_id: datasetId } : {}),
          },
          operatorToken,
        ),
      )
      if (!response) return
      updateEntry(id, { loading: false, response, error: undefined })
    } catch (error) {
      if (!session.isCurrent()) return
      updateEntry(id, {
        loading: false,
        error: isApiError(error)
          ? error.message
          : 'The decision request could not be completed. Retry when the API is available.',
      })
    }
  }

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (isLoading) return
    const currentQuestion = question
    setQuestion('')
    void ask(currentQuestion)
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <PageHeader
        title="AI Decision Intelligence"
        description="Ask a supply-chain question and receive a traceable explanation based on registered analytical services. The assistant does not execute operational actions."
        actions={
          <div className="flex items-center gap-2 rounded-md border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600">
            <Database size={14} className="text-[#197c79]" />
            <span className="max-w-48 truncate">
              {datasetId ? `Dataset ${datasetId}` : 'Dataset selected by API'}
            </span>
          </div>
        }
      />

      <div className="rounded-lg border border-teal-200 bg-teal-50/70 p-4">
        <div className="flex items-start gap-3">
          <BrainCircuit className="mt-0.5 shrink-0 text-[#197c79]" size={19} />
          <div>
            <p className="text-sm font-semibold text-[#102b3a]">
              Controlled decision support · deterministic fallback
            </p>
            <p className="mt-1 text-xs leading-5 text-slate-600">
              No LLM provider is configured. Questions are routed to a fixed allowlist of
              backend analyses; answers cite returned evidence, and all proposed actions
              remain subject to human review.
            </p>
          </div>
        </div>
      </div>

      {conversation.length === 0 ? (
        <SectionCard
          title="Start with a supply question"
          description="Choose a suggested question or enter your own. No example answers or analytics are preloaded."
        >
          <EmptyState
            title="No questions asked yet"
            description="The assistant will run only the relevant registered analysis after you submit a question."
          />
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            {suggestedQuestions.map((prompt) => (
              <button
                key={prompt}
                type="button"
                disabled={isLoading}
                onClick={() => void ask(prompt)}
                className="flex min-h-11 items-center justify-between gap-3 rounded-md border border-slate-200 bg-white px-3 py-2 text-left text-xs font-medium text-slate-700 transition hover:border-teal-300 hover:bg-teal-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <span>{prompt}</span>
                <ArrowUpRight className="shrink-0 text-[#197c79]" size={14} />
              </button>
            ))}
          </div>
        </SectionCard>
      ) : (
        <div className="space-y-5" aria-live="polite">
          {conversation.map((entry) => (
            <article key={entry.id} className="space-y-3">
              <div className="ml-auto max-w-3xl rounded-lg border border-teal-200 bg-teal-50 px-4 py-3">
                <p className="text-[10px] font-semibold uppercase tracking-wide text-teal-800">
                  Your question
                </p>
                <p className="mt-1 break-words text-sm leading-5 text-slate-800">{entry.question}</p>
              </div>
              {entry.loading && <LoadingState label="Running registered analyses..." />}
              {entry.error && (
                <div className="space-y-3">
                  <ErrorState title="Unable to get a decision response" message={entry.error} />
                  <button
                    type="button"
                    onClick={() => void ask(entry.question, entry.id)}
                    disabled={isLoading}
                    className="inline-flex min-h-10 items-center gap-2 rounded-md border border-slate-300 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    <RotateCcw size={15} />
                    Retry
                  </button>
                </div>
              )}
              {entry.response && <DecisionAnswer response={entry.response} />}
            </article>
          ))}
        </div>
      )}

      <SectionCard title="Ask a question" description="Maximum 1,000 characters.">
        <form onSubmit={handleSubmit} className="space-y-3">
          <label htmlFor="decision-question" className="sr-only">
            Ask about medicine availability, risk, expiry, procurement or redistribution
          </label>
          <textarea
            id="decision-question"
            value={question}
            maxLength={1000}
            rows={3}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder="Ask about medicine availability, stockout risk, expiry, procurement, redistribution, or supplier delays..."
            className="w-full resize-y rounded-md border border-slate-300 bg-white px-3 py-3 text-sm text-slate-800 outline-none transition placeholder:text-slate-400 focus:border-teal-600 focus:ring-2 focus:ring-teal-100"
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-[11px] text-slate-500">{question.length}/1000 characters</p>
            <button
              type="submit"
              disabled={!question.trim() || isLoading}
              className="inline-flex min-h-10 items-center gap-2 rounded-md bg-[#126d6b] px-4 text-sm font-semibold text-white transition hover:bg-[#0e5b59] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Send size={15} />
              Ask assistant
            </button>
          </div>
        </form>
      </SectionCard>
    </div>
  )
}
