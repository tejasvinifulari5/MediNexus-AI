import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'

interface Props {
  children: ReactNode
}

interface State {
  hasError: boolean
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false }

  static getDerivedStateFromError(): State {
    return { hasError: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('MediNexus UI error:', error, info)
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
          <div className="max-w-md rounded-lg border border-rose-200 bg-white p-6 text-center shadow-sm">
            <AlertTriangle className="mx-auto text-rose-600" size={24} />
            <h1 className="mt-3 text-lg font-semibold text-slate-900">The application encountered an error</h1>
            <p className="mt-2 text-sm text-slate-500">
              Refresh the page to retry. If the issue continues, verify the frontend and API configuration.
            </p>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}
