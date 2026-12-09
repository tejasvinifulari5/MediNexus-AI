import { AlertCircle, Inbox, LoaderCircle } from 'lucide-react'

export function LoadingState({ label = 'Loading data...' }: { label?: string }) {
  return (
    <div className="flex min-h-36 items-center justify-center rounded-lg border border-slate-200 bg-white">
      <div className="flex items-center gap-3 text-sm text-slate-500">
        <LoaderCircle className="animate-spin text-[#197c79]" size={18} />
        {label}
      </div>
    </div>
  )
}

export function ErrorState({
  title = 'Unable to load data',
  message,
}: {
  title?: string
  message: string
}) {
  return (
    <div className="flex min-h-36 items-start gap-3 rounded-lg border border-rose-200 bg-rose-50 p-5">
      <AlertCircle className="mt-0.5 shrink-0 text-rose-600" size={18} />
      <div>
        <h3 className="text-sm font-semibold text-rose-800">{title}</h3>
        <p className="mt-1 text-sm text-rose-700">{message}</p>
      </div>
    </div>
  )
}

export function EmptyState({
  title,
  description,
}: {
  title: string
  description: string
}) {
  return (
    <div className="flex min-h-44 flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-slate-50 px-6 text-center">
      <Inbox size={22} className="text-slate-400" />
      <h3 className="mt-3 text-sm font-semibold text-slate-700">{title}</h3>
      <p className="mt-1 max-w-md text-sm text-slate-500">{description}</p>
    </div>
  )
}
