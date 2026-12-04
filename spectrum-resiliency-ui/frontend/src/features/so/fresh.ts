// A manual Refresh asks the server to read the latest evidence now (not the cached copy). The flag is taken by the next request of that kind.
import { useCallback } from 'react'
import { useQueryClient } from '@tanstack/react-query'

const wanted = new Set<string>()
export const takeFresh = (kind: string): Record<string, string> => (wanted.delete(kind) ? { fresh: '1' } : {})

/** One refresh for every Pipeline Health view: the status board, the overview and the product list read again, bypassing the server cache. */
export function useRefreshAll() {
  const qc = useQueryClient()
  return useCallback(() => {
    ;['cc', 'pipeline', 'products'].forEach((k) => wanted.add(k))
    return qc.invalidateQueries({ predicate: (q) => ['so-cc', 'so-pipeline', 'so-products', 'so-incidents'].includes(String(q.queryKey[0])) })
  }, [qc])
}
