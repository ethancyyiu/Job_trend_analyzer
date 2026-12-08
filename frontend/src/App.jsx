import {useState, useEffect, useLayoutEffect, useRef} from 'react'
import {DailyTrends} from "./pages/DailyTrends.jsx"
import {SkillsView} from "./pages/SkillsView.jsx"
import {Postings} from "./pages/Postings.jsx"
import {Salary} from "./pages/Salary.jsx"
import Layout from "./components/Layout.jsx"
import axios from 'axios'
import {Analytics} from "@vercel/analytics/react"
import {ResumeAnalyzer} from "./pages/Resume.jsx"
import Overview from "./pages/Overview.jsx"
import JobGraph from "./pages/JobGraph.jsx"
import { loadJobGraph } from './jobGraphData.js'
import './styles/mobile.css'


const API_BASE = import.meta.env.VITE_API_URL || ''
const routeToPage = {
  '/overview': 'Overview',
  '/jobs': 'Postings',
  '/skills': 'SkillsView',
  '/salary': 'Salary',
  '/trends': 'DailyTrends',
  '/advisor': 'ResumeAnalyzer',
  '/network': 'JobGraph',
}
const pageToRoute = Object.fromEntries(Object.entries(routeToPage).map(([route, page]) => [page, route]))

export default function App() {
  const [page, setPage] = useState(() => routeToPage[window.location.pathname] || 'Overview')
  const [cache, setCache] = useState({})
  const requestedEndpoints = useRef(new Set())

  // Do not let a direct revisit restore the scroll position from a previous
  // dashboard session. This is restored when the app unmounts.
  useEffect(() => {
    if (!('scrollRestoration' in window.history)) return undefined

    const previousScrollRestoration = window.history.scrollRestoration
    window.history.scrollRestoration = 'manual'
    return () => {
      window.history.scrollRestoration = previousScrollRestoration
    }
  }, [])

  useEffect(() => {
    const onPopState = () => setPage(routeToPage[window.location.pathname] || 'Overview')
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  useEffect(() => {
    if (window.location.pathname === '/network') return undefined
    const preload = () => {
      loadJobGraph(60).catch(() => {})
      if (window.WebGLRenderingContext) import('3d-force-graph').catch(() => {})
    }
    let idleId
    const timer = window.setTimeout(() => {
      if (window.requestIdleCallback) idleId = window.requestIdleCallback(preload, { timeout: 5000 })
      else preload()
    }, 2000)
    return () => {
      window.clearTimeout(timer)
      if (idleId != null) window.cancelIdleCallback(idleId)
    }
  }, [])

  const navigate = (nextPage) => {
    const route = pageToRoute[nextPage]
    if (route && window.location.pathname !== route) window.history.pushState({}, '', route)
    setPage(nextPage)
  }

  // Pages are swapped in place rather than through URL routes. Reset once
  // immediately and once after the browser has finished its initial layout.
  useLayoutEffect(() => {
    const resetScroll = () => window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
    resetScroll()
    const frame = window.requestAnimationFrame(resetScroll)
    return () => window.cancelAnimationFrame(frame)
  }, [page])

  useEffect(() => {
    const endpointsByPage = {
      // Warm the expensive salary aggregation while the initial dashboard is shown.
      Overview: ['/trends', '/skills', '/postings', '/salary', '/metadata'],
      DailyTrends: ['/trends', '/trends/forecast', '/metadata'],
      SkillsView: ['/skills', '/metadata'],
      Postings: ['/postings', '/metadata'],
      Salary: ['/salary', '/metadata'],
      ResumeAnalyzer: ['/metadata'],
    }
    const endpoints = endpointsByPage[page] || []
    endpoints.forEach((endpoint) => {
      if (requestedEndpoints.current.has(endpoint)) return
      requestedEndpoints.current.add(endpoint)
      axios.get(`${API_BASE}${endpoint}`).then(function (res) {
        setCache((prev) => ({ ...prev, [endpoint]: res.data }))
      }).catch(function (error) {
        console.warn(`API fetch failed for ${endpoint}:`, error?.message || error)
        setCache((prev) => ({ ...prev, [endpoint]: null }))
      })
    })
  }, [page])

  let showing_page
  if (page === "Overview") showing_page = <Overview trends={cache['/trends']} skills={cache['/skills']} postings={cache['/postings']} lastScrapedAt={cache['/metadata']?.last_scraped_at} />
  else if (page === "DailyTrends") showing_page = <DailyTrends cachedData={cache['/trends']} forecastData={cache['/trends/forecast']} />
  else if (page === "SkillsView") showing_page = <SkillsView cachedData={cache['/skills']} />
  else if (page === "Salary") showing_page = <Salary cachedData={cache['/salary']} />
  else if (page === "ResumeAnalyzer") showing_page = <ResumeAnalyzer />
  else if (page === "JobGraph") showing_page = <JobGraph />
  else showing_page = <Postings cachedData={cache['/postings']} />

  return (
    <div style = {{fontFamily: "Inter, sans-serif", padding: "0", width: "100%"}}>
      <Layout page={page} setPage={navigate} lastScrapedAt={cache['/metadata']?.last_scraped_at}>
        {showing_page}
      </Layout>
      <Analytics />
    </div>
  )
}
