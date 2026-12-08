import axios from 'axios'

const API_BASE = import.meta.env.VITE_API_URL || ''
const cache = new Map()

export function loadJobGraph(limit, refresh = false) {
  const cached = cache.get(limit)
  if (!refresh && cached && cached.expires > Date.now()) return cached.promise

  const promise = axios.get(`${API_BASE}/job-graph`, { params: { limit, v: 9 } })
    .then((response) => response.data)
    .catch((error) => {
      if (cache.get(limit)?.promise === promise) cache.delete(limit)
      throw error
    })
  cache.set(limit, { promise, expires: Date.now() + 300_000 })
  return promise
}
