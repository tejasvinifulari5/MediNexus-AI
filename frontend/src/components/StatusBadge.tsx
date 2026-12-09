interface StatusBadgeProps {
  status: 'connected' | 'checking' | 'unavailable' | 'critical' | 'high' | 'medium' | 'low'
  label?: string
}

const styles: Record<StatusBadgeProps['status'], string> = {
  connected: 'border-emerald-200 bg-emerald-50 text-emerald-700',
  checking: 'border-slate-200 bg-slate-50 text-slate-600',
  unavailable: 'border-rose-200 bg-rose-50 text-rose-700',
  critical: 'border-rose-200 bg-rose-50 text-rose-700',
  high: 'border-orange-200 bg-orange-50 text-orange-700',
  medium: 'border-amber-200 bg-amber-50 text-amber-700',
  low: 'border-emerald-200 bg-emerald-50 text-emerald-700',
}

export function StatusBadge({ status, label }: StatusBadgeProps) {
  return (
    <span className={`inline-flex rounded-full border px-2 py-1 text-[11px] font-semibold ${styles[status]}`}>
      {label ?? status.replace('_', ' ')}
    </span>
  )
}
