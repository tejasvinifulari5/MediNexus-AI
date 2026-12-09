import type { LucideIcon } from 'lucide-react'

interface StatCardProps {
  label: string
  value: string | number
  detail: string
  icon: LucideIcon
  tone?: 'navy' | 'teal' | 'amber' | 'rose'
}

const tones = {
  navy: 'bg-[#edf3f7] text-[#274b64]',
  teal: 'bg-[#edf7f5] text-[#197c79]',
  amber: 'bg-[#fff7e8] text-[#9a6700]',
  rose: 'bg-[#fff0f0] text-[#a54848]',
}

export function StatCard({
  label,
  value,
  detail,
  icon: Icon,
  tone = 'teal',
}: StatCardProps) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-5">
      <div className="flex items-start justify-between">
        <div>
          <p className="text-xs font-medium text-slate-500">{label}</p>
          <p className="mt-3 text-2xl font-semibold tracking-tight text-[#102b3a]">{value}</p>
        </div>
        <div className={`flex h-9 w-9 items-center justify-center rounded-md ${tones[tone]}`}>
          <Icon size={18} strokeWidth={1.9} />
        </div>
      </div>
      <p className="mt-3 text-xs text-slate-400">{detail}</p>
    </div>
  )
}
