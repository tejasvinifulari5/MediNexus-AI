import { useCallback, useEffect, useRef, useState } from 'react'
import { apiClient } from '../lib/api'
import type { ApiErrorShape } from '../types/api'

export function useApiRequest<T>(requestData: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<ApiErrorShape | null>(null)
  const mounted = useRef(true)
  const requestId = useRef(0)
  const hasData = useRef(false)

  const refresh = useCallback(async () => {
    const request = ++requestId.current
    setError(null)
    setRefreshing(true)
    if (!hasData.current) setLoading(true)
    try {
      const result = await requestData()
      if (!mounted.current || request !== requestId.current) return
      setData(result)
      hasData.current = true
    } catch (reason) {
      if (!mounted.current || request !== requestId.current) return
      const failure = reason as Partial<ApiErrorShape>
      setError({
        status: typeof failure.status === 'number' ? failure.status : 0,
        message:
          typeof failure.message === 'string'
            ? failure.message
            : 'The API request could not be completed.',
        details: failure.details,
      })
    } finally {
      if (mounted.current && request === requestId.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [requestData])

  useEffect(() => {
    mounted.current = true
    void refresh()
    return () => {
      mounted.current = false
    }
  }, [refresh])

  return { data, loading, refreshing, error, refresh }
}

export function useApiCollection<T>(endpoint: string) {
  const requestData = useCallback(async () => {
    const response = await apiClient.get<T>(endpoint)
    return response.data
  }, [endpoint])
  return useApiRequest(requestData)
}
