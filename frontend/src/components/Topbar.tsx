import { Menu, Wifi, WifiOff } from 'lucide-react'

interface TopbarProps {
  title: string
  breadcrumb: string
  datasetId: string | null
  apiStatus: 'checking' | 'connected' | 'unavailable'
  onMenu: () => void
}

export function Topbar({
  title,
  breadcrumb,
  datasetId,
  apiStatus,
  onMenu,
}: TopbarProps) {
  const statusStyles = {
    checking: 'border-slate-200 bg-slate-50 text-slate-600',
    connected: 'border-emerald-200 bg-emerald-50 text-emerald-700',
    unavailable: 'border-rose-200 bg-rose-50 text-rose-700',
  }

  return (
    <header className="flex h-20 items-center border-b border-slate-200 bg-white px-4 sm:px-6 lg:px-8">
      <button
        type="button"
        onClick={onMenu}
        className="mr-3 rounded-md border border-slate-200 p-2 text-slate-600 lg:hidden"
        aria-label="Open navigation"
      >
        <Menu size={20} />
      </button>
      <div className="min-w-0">
        <p className="truncate text-[11px] font-medium text-slate-400">{breadcrumb}</p>
        <h1 className="mt-0.5 truncate text-lg font-semibold tracking-tight text-[#102b3a]">{title}</h1>
      </div>
      <div className="ml-auto flex items-center gap-2 sm:gap-3">
        {datasetId && (
          <div className="hidden rounded-md border border-slate-200 bg-slate-50 px-3 py-2 md:block">
            <p className="text-[9px] font-semibold uppercase tracking-[0.12em] text-slate-400">Dataset</p>
            <p className="mt-0.5 max-w-44 truncate font-mono text-[11px] text-slate-700">{datasetId}</p>
          </div>
        )}
        <div className={`flex items-center gap-2 rounded-md border px-2.5 py-2 text-xs font-medium ${statusStyles[apiStatus]}`}>
          {apiStatus === 'unavailable' ? <WifiOff size={14} /> : <Wifi size={14} />}
          <span className="hidden sm:inline">
            {apiStatus === 'checking'
              ? 'Checking API'
              : apiStatus === 'connected'
                ? 'API connected'
                : 'API unavailable'}
          </span>
        </div>
      </div>
    </header>
  )
}
