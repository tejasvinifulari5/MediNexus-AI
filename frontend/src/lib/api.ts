import axios, { AxiosError } from 'axios'
import type {
  ApiErrorShape,
  CrisisLabRunRequest,
  CrisisLabRunResponse,
  DecisionAssistantResponse,
  DecisionQuestionRequest,
  DemoBaselineRestoreResponse,
  ExpiryIntelligenceResponse,
  HealthResponse,
  InventoryPositionResponse,
  TransferProposalAuditResponse,
  TransferProposalDetailResponse,
  TransferProposalGenerationRequest,
  TransferProposalGenerationResponse,
  TransferProposalListResponse,
  TransferProposalReviewRequest,
  TransferProposalStatus,
  TransferOperatorIdentityResponse,
  TransferEligibilityResponse,
  TransferOptimizerResponse,
  StockoutRiskResponse,
  EvaluationRunListResponse,
  EvaluationRunResponse,
  SystemReadinessResponse,
} from '../types/api'

export const apiClient = axios.create({
  baseURL:
    import.meta.env.VITE_API_BASE_URL ||
    (import.meta.env.DEV ? '' : 'http://localhost:8000'),
  timeout: 10000,
  headers: {
    Accept: 'application/json',
  },
})

function operatorAuthConfig(token: string) {
  if (!token.trim()) {
    throw new Error('A valid local operator token is required.')
  }
  return { headers: { Authorization: `Bearer ${token}` } }
}

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: unknown }>) => {
    const status = error.response?.status ?? 0
    const detail = error.response?.data?.detail
    const isAuthorizationError = status === 401 || status === 403
    const normalized: ApiErrorShape = {
      status,
      message:
        status === 0
          ? 'The API is unavailable. Confirm the backend is running.'
          : status === 401
            ? 'The local operator token is missing or invalid.'
            : status === 403
              ? 'The current operator is not authorized to perform this action.'
              : typeof detail === 'string'
                ? detail
                : 'The API request could not be completed.',
      details: isAuthorizationError ? undefined : detail,
    }
    return Promise.reject(normalized)
  },
)

export async function askDecisionQuestion(
  request: DecisionQuestionRequest,
  token: string,
): Promise<DecisionAssistantResponse> {
  const response = await apiClient.post<DecisionAssistantResponse>(
    '/api/v1/decision-intelligence/ask',
    request,
    { ...operatorAuthConfig(token), timeout: 60000 },
  )
  return response.data
}

export async function getApiHealth(): Promise<HealthResponse> {
  const response = await apiClient.get<HealthResponse>('/health')
  return response.data
}

export async function getSystemReadiness(): Promise<SystemReadinessResponse> {
  const response = await apiClient.get<SystemReadinessResponse>('/api/v1/readiness', {
    timeout: 120000,
  })
  return response.data
}

export async function restoreDemoBaseline(token: string): Promise<DemoBaselineRestoreResponse> {
  const response = await apiClient.post<DemoBaselineRestoreResponse>(
    '/api/v1/demo/restore-baseline',
    { confirmation: 'RESTORE SYNTHETIC DEMO BASELINE' },
    { ...operatorAuthConfig(token), timeout: 120000 },
  )
  return response.data
}

export async function getStockoutRisks(
  datasetId: string,
): Promise<StockoutRiskResponse> {
  const response = await apiClient.get<StockoutRiskResponse>(
    '/api/v1/stockout-risks',
    { params: { dataset_id: datasetId }, timeout: 60000 },
  )
  return response.data
}

export async function getInventoryPositions(
  datasetId: string,
): Promise<InventoryPositionResponse> {
  const response = await apiClient.get<InventoryPositionResponse>(
    '/api/v1/inventory-positions',
    { params: { dataset_id: datasetId } },
  )
  return response.data
}

export async function getExpiryIntelligence(
  datasetId: string,
): Promise<ExpiryIntelligenceResponse> {
  const response = await apiClient.get<ExpiryIntelligenceResponse>(
    '/api/v1/expiry-intelligence',
    { params: { dataset_id: datasetId } },
  )
  return response.data
}

export async function getTransferEligibility(
  datasetId: string,
): Promise<TransferEligibilityResponse> {
  const response = await apiClient.get<TransferEligibilityResponse>(
    '/api/v1/transfers/eligibility',
    { params: { dataset_id: datasetId }, timeout: 60000 },
  )
  return response.data
}

export async function runTransferOptimization(
  datasetId: string,
  token: string,
): Promise<TransferOptimizerResponse> {
  const response = await apiClient.post<TransferOptimizerResponse>(
    '/api/v1/transfers/optimize',
    { dataset_id: datasetId },
    { timeout: 60000, ...operatorAuthConfig(token) },
  )
  return response.data
}

export async function runCrisisLab(
  request: CrisisLabRunRequest,
  token: string,
): Promise<CrisisLabRunResponse> {
  const response = await apiClient.post<CrisisLabRunResponse>(
    '/api/v1/crisis-lab/runs',
    request,
    { timeout: 60000, ...operatorAuthConfig(token) },
  )
  return response.data
}

export async function generateTransferProposals(
  request: TransferProposalGenerationRequest,
  token: string,
): Promise<TransferProposalGenerationResponse> {
  const response = await apiClient.post<TransferProposalGenerationResponse>(
    '/api/v1/transfers/proposals/generate',
    request,
    {
      timeout: 60000,
      ...operatorAuthConfig(token),
    },
  )
  return response.data
}

export async function getTransferOperator(
  token: string,
): Promise<TransferOperatorIdentityResponse> {
  const response = await apiClient.get<TransferOperatorIdentityResponse>(
    '/api/v1/transfers/operator',
    operatorAuthConfig(token),
  )
  return response.data
}

export async function getTransferProposals(
  datasetId: string,
  token: string,
  status?: TransferProposalStatus,
): Promise<TransferProposalListResponse> {
  const response = await apiClient.get<TransferProposalListResponse>(
    '/api/v1/transfers/proposals',
    { params: { dataset_id: datasetId, status }, ...operatorAuthConfig(token) },
  )
  return response.data
}

export async function getTransferProposal(
  proposalId: string,
  token: string,
): Promise<TransferProposalDetailResponse> {
  const response = await apiClient.get<TransferProposalDetailResponse>(
    `/api/v1/transfers/proposals/${encodeURIComponent(proposalId)}`,
    operatorAuthConfig(token),
  )
  return response.data
}

export async function getTransferProposalAudit(
  proposalId: string,
  token: string,
): Promise<TransferProposalAuditResponse> {
  const response = await apiClient.get<TransferProposalAuditResponse>(
    `/api/v1/transfers/proposals/${encodeURIComponent(proposalId)}/audit`,
    operatorAuthConfig(token),
  )
  return response.data
}

export async function reviewTransferProposal(
  proposalId: string,
  decision: 'approve' | 'reject',
  request: TransferProposalReviewRequest,
  token: string,
): Promise<TransferProposalDetailResponse> {
  const response = await apiClient.post<TransferProposalDetailResponse>(
    `/api/v1/transfers/proposals/${encodeURIComponent(proposalId)}/${decision}`,
    request,
    operatorAuthConfig(token),
  )
  return response.data
}

export async function runEvaluation(
  datasetId: string,
  token: string,
): Promise<EvaluationRunResponse> {
  const response = await apiClient.post<EvaluationRunResponse>(
    '/api/v1/evaluations/runs',
    { dataset_id: datasetId },
    { timeout: 120000, ...operatorAuthConfig(token) },
  )
  return response.data
}

export async function getEvaluationRuns(
  datasetId: string,
  token: string,
): Promise<EvaluationRunListResponse> {
  const response = await apiClient.get<EvaluationRunListResponse>(
    '/api/v1/evaluations/runs',
    { params: { dataset_id: datasetId }, ...operatorAuthConfig(token) },
  )
  return response.data
}

export async function getEvaluationRun(
  runId: string,
  token: string,
): Promise<EvaluationRunResponse> {
  const response = await apiClient.get<EvaluationRunResponse>(
    `/api/v1/evaluations/runs/${encodeURIComponent(runId)}`,
    operatorAuthConfig(token),
  )
  return response.data
}
