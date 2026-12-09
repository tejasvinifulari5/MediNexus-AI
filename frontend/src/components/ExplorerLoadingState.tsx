export function ExplorerLoadingState() {
  return (
    <div className="space-y-5" aria-label="Loading explorer data" aria-busy="true">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {Array.from({ length: 4 }, (_, index) => (
          <div key={index} className="h-28 animate-pulse rounded-lg border border-slate-200 bg-white p-5">
            <div className="h-3 w-24 rounded bg-slate-100" />
            <div className="mt-5 h-7 w-14 rounded bg-slate-100" />
            <div className="mt-3 h-3 w-32 rounded bg-slate-100" />
          </div>
        ))}
      </div>
      <div className="h-16 animate-pulse rounded-lg border border-slate-200 bg-white" />
      <div className="overflow-hidden rounded-lg border border-slate-200 bg-white p-5">
        <div className="mb-5 h-8 animate-pulse rounded bg-slate-100" />
        {Array.from({ length: 6 }, (_, index) => (
          <div key={index} className="mb-3 h-10 animate-pulse rounded bg-slate-50" />
        ))}
      </div>
    </div>
  )
}
