import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, ArrowUpDown } from 'lucide-react'
import { useMemo, useState } from 'react'

export type SortValue = string | number | null

export interface SortableColumn<T> {
  id: string
  header: string
  render: (row: T) => React.ReactNode
  sortValue: (row: T) => SortValue
}

interface SortableTableProps<T> {
  columns: SortableColumn<T>[]
  rows: T[]
  rowKey: (row: T) => string
  rowLabel: (row: T) => string
  initialSort: { id: string; direction: 'asc' | 'desc' }
  onRowSelect: (row: T) => void
  pageSize?: number
}

export function SortableTable<T>({
  columns,
  rows,
  rowKey,
  rowLabel,
  initialSort,
  onRowSelect,
  pageSize,
}: SortableTableProps<T>) {
  const [sort, setSort] = useState(initialSort)
  const [page, setPage] = useState(0)

  const sortedRows = useMemo(() => {
    const column = columns.find((item) => item.id === sort.id)
    if (!column) return rows
    return [...rows].sort((a, b) => {
      const left = column.sortValue(a)
      const right = column.sortValue(b)
      if (left === null || left === undefined) return right === null || right === undefined ? 0 : 1
      if (right === null || right === undefined) return -1
      const result =
        typeof left === 'number' && typeof right === 'number'
          ? left - right
          : String(left).localeCompare(String(right), undefined, {
              numeric: true,
              sensitivity: 'base',
            })
      return sort.direction === 'asc' ? result : -result
    })
  }, [columns, rows, sort])

  const selectRow = (row: T) => onRowSelect(row)
  const pageCount = pageSize ? Math.max(1, Math.ceil(sortedRows.length / pageSize)) : 1
  const currentPage = Math.min(page, pageCount - 1)
  const visibleRows = pageSize
    ? sortedRows.slice(currentPage * pageSize, (currentPage + 1) * pageSize)
    : sortedRows
  const firstVisibleRow = sortedRows.length === 0 ? 0 : currentPage * (pageSize ?? sortedRows.length) + 1
  const lastVisibleRow = Math.min((currentPage + 1) * (pageSize ?? sortedRows.length), sortedRows.length)

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[900px] border-collapse text-left">
        <thead>
          <tr className="border-b border-slate-200 bg-slate-50">
            {columns.map((column) => {
              const active = sort.id === column.id
              const direction = active ? sort.direction : null
              const SortIcon = direction === 'asc' ? ArrowUp : direction === 'desc' ? ArrowDown : ArrowUpDown
              return (
                <th
                  key={column.id}
                  scope="col"
                  aria-sort={direction === 'asc' ? 'ascending' : direction === 'desc' ? 'descending' : 'none'}
                  className="px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-slate-500"
                >
                  <button
                    type="button"
                    onClick={() =>
                      {
                        setPage(0)
                        setSort((current) => ({
                          id: column.id,
                          direction:
                            current.id === column.id && current.direction === 'asc' ? 'desc' : 'asc',
                        }))
                      }
                    }
                    className="inline-flex items-center gap-1.5 whitespace-nowrap hover:text-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#197c79]"
                    aria-label={`Sort by ${column.header}${active ? `, currently ${sort.direction}ending` : ''}`}
                  >
                    {column.header}
                    <SortIcon size={13} aria-hidden="true" />
                  </button>
                </th>
              )
            })}
          </tr>
        </thead>
        <tbody>
          {visibleRows.map((row) => (
            <tr
              key={rowKey(row)}
              tabIndex={0}
              aria-label={rowLabel(row)}
              onClick={() => selectRow(row)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  selectRow(row)
                }
              }}
              className="cursor-pointer border-b border-slate-100 last:border-0 hover:bg-[#f7fbfa] focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[#197c79]"
            >
              {columns.map((column) => (
                <td key={column.id} className="px-4 py-3 text-sm text-slate-700">
                  {column.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {pageSize && (
        <div className="flex flex-col gap-3 border-t border-slate-100 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-xs text-slate-500" aria-live="polite">
            Showing {firstVisibleRow}–{lastVisibleRow} of {sortedRows.length}
          </p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setPage(currentPage - 1)}
              disabled={currentPage === 0}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <ArrowLeft size={13} aria-hidden="true" />
              Previous
            </button>
            <span className="text-xs text-slate-500">Page {currentPage + 1} of {pageCount}</span>
            <button
              type="button"
              onClick={() => setPage(Math.min(pageCount - 1, currentPage + 1))}
              disabled={currentPage >= pageCount - 1}
              className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Next
              <ArrowRight size={13} aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
