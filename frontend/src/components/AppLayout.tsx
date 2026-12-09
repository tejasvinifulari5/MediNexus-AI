import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { navigationItems } from '../lib/navigation'
import { getApiHealth } from '../lib/api'
import { createAuthSessionController, type AuthRouteScope, type AuthSessionController } from '../lib/authSession'
import type { TransferOperatorIdentityResponse } from '../types/api'
import { Sidebar } from './Sidebar'
import { Topbar } from './Topbar'

export interface ApiLayoutContext {
  apiStatus: 'checking' | 'connected' | 'unavailable'
  datasetId: string | null
  refreshStatus: () => Promise<void>
  operatorToken: string
  replaceOperatorToken: (token: string) => void
  operatorIdentity: TransferOperatorIdentityResponse | null
  setOperatorIdentity: Dispatch<SetStateAction<TransferOperatorIdentityResponse | null>>
  authSessionGeneration: number
  invalidateAuthSession: () => number
  createAuthRouteScope: () => AuthRouteScope
}

export function AppLayout() {
  const location = useLocation()
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [apiStatus, setApiStatus] = useState<ApiLayoutContext['apiStatus']>('checking')
  const [datasetId, setDatasetId] = useState<string | null>(null)
  const [operatorToken, setOperatorToken] = useState('')
  const [operatorIdentity, setOperatorIdentity] = useState<TransferOperatorIdentityResponse | null>(null)
  const [authSessionGeneration, setAuthSessionGeneration] = useState(0)
  const authSessionControllerRef = useRef<AuthSessionController | null>(null)
  if (!authSessionControllerRef.current) {
    authSessionControllerRef.current = createAuthSessionController()
  }
  const authSessionController = authSessionControllerRef.current
  const invalidateAuthSession = useCallback(() => {
    const generation = authSessionController.invalidate()
    setAuthSessionGeneration(generation)
    return generation
  }, [authSessionController])
  const createAuthRouteScope = useCallback(
    () => authSessionController.createRouteScope(),
    [authSessionController],
  )
  const replaceOperatorToken = useCallback((token: string) => {
    invalidateAuthSession()
    setOperatorToken(token)
    setOperatorIdentity(null)
  }, [invalidateAuthSession])

  const refreshStatus = async () => {
    setApiStatus('checking')
    try {
      const response = await getApiHealth()
      setDatasetId(response.dataset_provenance?.dataset_id ?? null)
      setApiStatus('connected')
    } catch {
      setDatasetId(null)
      setApiStatus('unavailable')
    }
  }

  useEffect(() => {
    void refreshStatus()
  }, [])

  const activeItem =
    navigationItems.find((item) =>
      item.to === '/' ? location.pathname === '/' : location.pathname.startsWith(item.to),
    ) ?? navigationItems[0]

  return (
    <div className="min-h-screen bg-[#f5f7f8] text-slate-800">
      <div className="flex min-h-screen">
        <Sidebar open={sidebarOpen} onClose={() => setSidebarOpen(false)} />
        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar
            title={activeItem.label}
            breadcrumb={`MediNexus AI / ${activeItem.label}`}
            datasetId={datasetId}
            apiStatus={apiStatus}
            onMenu={() => setSidebarOpen(true)}
          />
          <main className="flex-1 overflow-y-auto px-4 py-6 sm:px-6 lg:px-8">
            <Outlet
              context={{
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
              } satisfies ApiLayoutContext}
            />
          </main>
        </div>
      </div>
    </div>
  )
}
