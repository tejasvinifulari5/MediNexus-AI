import { NavLink } from 'react-router-dom'
import { Activity, PanelLeftClose } from 'lucide-react'
import { navigationItems } from '../lib/navigation'

interface SidebarProps {
  open: boolean
  onClose: () => void
}

export function Sidebar({ open, onClose }: SidebarProps) {
  return (
    <>
      {open && (
        <button
          type="button"
          aria-label="Close navigation"
          className="fixed inset-0 z-30 bg-slate-950/25 lg:hidden"
          onClick={onClose}
        />
      )}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-64 flex-col border-r border-slate-200 bg-white transition-transform lg:static lg:translate-x-0 ${
          open ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="flex h-20 items-center border-b border-slate-100 px-5">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-[#0d4f4f] text-white">
            <Activity size={21} strokeWidth={2.2} />
          </div>
          <div className="ml-3">
            <div className="text-[15px] font-semibold tracking-tight text-[#102b3a]">MediNexus AI</div>
            <div className="mt-0.5 text-[10px] font-medium uppercase tracking-[0.18em] text-slate-400">
              Supply Intelligence
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="ml-auto rounded-md p-2 text-slate-500 lg:hidden"
            aria-label="Close sidebar"
          >
            <PanelLeftClose size={18} />
          </button>
        </div>
        <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-5">
          {navigationItems.map(({ label, to, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === '/'}
              onClick={onClose}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-md px-3 py-2.5 text-[13px] font-medium transition-colors ${
                  isActive
                    ? 'bg-[#edf7f5] text-[#0d5d5a]'
                    : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                }`
              }
            >
              <Icon size={18} strokeWidth={1.8} />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="border-t border-slate-100 p-4">
          <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Data scope</p>
            <p className="mt-1 text-xs font-medium text-slate-700">Synthetic prototype</p>
          </div>
        </div>
      </aside>
    </>
  )
}
