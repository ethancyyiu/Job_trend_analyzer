import { useEffect, useMemo, useRef, useState } from 'react'
import axios from 'axios'
import './JobGraph.css'

const API_BASE = import.meta.env.VITE_API_URL || ''
const EMPTY = []
const COLORS = {
  'software engineer': '#65d7f4',
  'data engineer': '#9b8cf7',
  'machine learning engineer': '#f8a45a',
  'data scientist': '#f472b6',
  'data analyst': '#80d7a2',
  others: '#f5ce6c',
}
const categoryName = (category) => category && category !== 'others' ? category : 'Other roles'
const colorFor = (category) => COLORS[category] || COLORS.others
const escapeHtml = (value) => String(value || '').replace(/[&<>"']/g, (character) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[character])
const supportsWebGL = () => {
  try {
    const canvas = document.createElement('canvas')
    return !!(canvas.getContext('webgl2') || canvas.getContext('webgl'))
  } catch { return false }
}
const salary = (job) => {
  if (job.salary_min == null && job.salary_max == null) return 'Not listed'
  const amount = (value) => value == null ? null : `$${Math.round(value).toLocaleString()}`
  return `${[amount(job.salary_min), amount(job.salary_max)].filter(Boolean).join(' – ')} ${job.salary_type === 'hourly' ? '/ hour' : job.salary_type === 'yearly' ? '/ year' : ''}`
}
const aimAt = (graph, node, reducedMotion) => {
  const camera = graph.cameraPosition()
  const dx = camera.x - node.x
  const dy = camera.y - node.y
  const dz = camera.z - node.z
  const length = Math.hypot(dx, dy, dz) || 1
  graph.cameraPosition({ x: node.x + 220 * dx / length, y: node.y + 220 * dy / length, z: node.z + 220 * dz / length }, node, reducedMotion ? 0 : 650)
}

export default function JobGraph() {
  const [limit, setLimit] = useState(200)
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [search, setSearch] = useState('')
  const [deferredSearch, setDeferredSearch] = useState('')
  const [category, setCategory] = useState('')
  const [company, setCompany] = useState('')
  const [location, setLocation] = useState('')
  const [skill, setSkill] = useState('')
  const [selectedId, setSelectedId] = useState(null)
  const [comparison, setComparison] = useState([])
  const [showAllResults, setShowAllResults] = useState(false)
  const [fullScreen, setFullScreen] = useState(false)
  const [webgl] = useState(supportsWebGL)
  const [graphError, setGraphError] = useState(false)
  const [reducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  const canvasRef = useRef(null)
  const stageRef = useRef(null)
  const graphRef = useRef(null)
  const highlightRef = useRef({ selectedId: null, neighbours: new Set() })

  useEffect(() => {
    const controller = new AbortController()
    axios.get(`${API_BASE}/job-graph`, { params: { limit }, signal: controller.signal })
      .then((response) => { setData(response.data); setError(''); setSelectedId(null); setComparison([]) })
      .catch((requestError) => { if (requestError.code !== 'ERR_CANCELED') setError('The job network could not be loaded. Please try again.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [limit, retry])

  useEffect(() => {
    const timer = window.setTimeout(() => setDeferredSearch(search), 220)
    return () => window.clearTimeout(timer)
  }, [search])

  useEffect(() => {
    const onFullscreenChange = () => setFullScreen(document.fullscreenElement === stageRef.current)
    document.addEventListener('fullscreenchange', onFullscreenChange)
    return () => document.removeEventListener('fullscreenchange', onFullscreenChange)
  }, [])

  const nodes = data?.nodes || EMPTY
  const links = data?.links || EMPTY
  const options = useMemo(() => ({
    categories: [...new Set(nodes.map((node) => node.category || 'others'))].sort(),
    companies: [...new Set(nodes.map((node) => node.company).filter(Boolean))].sort(),
    locations: [...new Set(nodes.map((node) => node.location).filter(Boolean))].sort(),
    skills: [...new Set(nodes.flatMap((node) => node.skills || []))].sort(),
  }), [nodes])
  const visibleNodes = useMemo(() => nodes.filter((node) => {
    const query = deferredSearch.trim().toLocaleLowerCase()
    return (!query || [node.title, node.company, node.location, ...(node.skills || [])].some((value) => String(value || '').toLocaleLowerCase().includes(query)))
      && (!category || (node.category || 'others') === category)
      && (!company || node.company === company)
      && (!location || node.location === location)
      && (!skill || (node.skills || []).some((value) => value.toLocaleLowerCase() === skill.toLocaleLowerCase()))
  }), [nodes, deferredSearch, category, company, location, skill])
  const visibleIds = useMemo(() => new Set(visibleNodes.map((node) => node.id)), [visibleNodes])
  const visibleLinks = useMemo(() => links.filter((link) => visibleIds.has(link.source) && visibleIds.has(link.target)), [links, visibleIds])
  const selected = nodes.find((node) => node.id === selectedId)
  const neighbours = useMemo(() => new Set(links.flatMap((link) => link.source === selectedId ? [link.target] : link.target === selectedId ? [link.source] : [])), [links, selectedId])
  const selectedLinks = useMemo(() => links.filter((link) => link.source === selectedId || link.target === selectedId).sort((a, b) => b.score - a.score), [links, selectedId])
  useEffect(() => {
    const element = canvasRef.current
    if (!webgl || !data || !visibleNodes.length || !element) return undefined
    let graph
    let observer
    let cancelled = false
    import('3d-force-graph').then(({ default: ForceGraph3D }) => {
      if (cancelled) return
      try {
        graph = new ForceGraph3D(element, { controlType: 'orbit', rendererConfig: { antialias: false, alpha: true } })
        graphRef.current = graph
        graph.backgroundColor('#0b1524').showNavInfo(false)
          .nodeId('id').nodeLabel((node) => `${escapeHtml(node.title)}<br>${escapeHtml(node.company || 'Company not listed')}`)
          .nodeColor((node) => {
            const { selectedId: current, neighbours: nearby } = highlightRef.current
            return current && node.id !== current && !nearby.has(node.id) ? '#344050' : node.id === current ? '#ffffff' : colorFor(node.category)
          })
          .nodeRelSize(limit === 200 ? 11 : 7).nodeVal((node) => node.id === highlightRef.current.selectedId ? (limit === 200 ? 30 : 12) : (limit === 200 ? 16 : 8))
          .nodeOpacity(.96).nodeResolution(8)
          .linkColor((link) => {
            const { selectedId: current } = highlightRef.current
            return current && link.source.id !== current && link.target.id !== current ? '#273344' : link.score >= .72 ? '#a7d8ed' : '#718da3'
          })
          .linkWidth((link) => link.score >= .72 ? (limit === 200 ? 2.5 : 1.8) : (limit === 200 ? 1.3 : .8)).linkOpacity(.7)
          .onNodeClick((node) => {
            setSelectedId(node.id)
            aimAt(graph, node, reducedMotion)
          })
          .warmupTicks(reducedMotion ? 90 : 40).cooldownTicks(reducedMotion ? 0 : 90).cooldownTime(4000)
          .onEngineStop(() => { if (!highlightRef.current.selectedId) graph.zoomToFit(reducedMotion ? 0 : 450, 55) })
        graph.d3Force('charge').strength(-105)
        graph.d3Force('link').distance((link) => 170 - link.score * 145)
        const resize = () => graph.width(element.clientWidth).height(element.clientHeight)
        observer = new ResizeObserver(resize)
        observer.observe(element)
        graph.graphData({ nodes: visibleNodes.map((node) => ({ ...node })), links: visibleLinks.map((link) => ({ ...link })) })
        resize()
        if (graph.renderer) graph.renderer().setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5))
      } catch (setupError) {
        console.warn('Job graph could not initialize', setupError)
        setGraphError(true)
      }
    }).catch((loadError) => { console.warn('Job graph library could not load', loadError); setGraphError(true) })
    return () => {
      cancelled = true
      observer?.disconnect()
      graph?.pauseAnimation()
      graph?._destructor?.()
      if (graphRef.current === graph) graphRef.current = null
      element.replaceChildren()
    }
  }, [data, visibleNodes, visibleLinks, webgl, reducedMotion, limit])

  useEffect(() => {
    highlightRef.current = { selectedId, neighbours }
    graphRef.current?.refresh()
  }, [selectedId, neighbours])
  const focusNode = (id) => {
    setSelectedId(id)
    const graphNode = graphRef.current?.graphData().nodes.find((node) => node.id === id)
    if (graphNode && Number.isFinite(graphNode.x)) {
      aimAt(graphRef.current, graphNode, reducedMotion)
    }
  }
  const toggleCompare = (id) => setComparison((current) => current.includes(id) ? current.filter((value) => value !== id) : [...current.slice(-1), id])
  const resetView = () => { setSelectedId(null); graphRef.current?.zoomToFit(reducedMotion ? 0 : 550, 55) }
  const toggleFullscreen = async () => {
    if (!document.fullscreenEnabled) return
    if (document.fullscreenElement) await document.exitFullscreen()
    else await stageRef.current?.requestFullscreen()
  }
  const comparedJobs = comparison.map((id) => nodes.find((node) => node.id === id)).filter(Boolean)
  const sharedComparisonSkills = comparedJobs.length === 2 ? comparedJobs[0].skills.filter((value) => comparedJobs[1].skills.some((other) => other.toLowerCase() === value.toLowerCase())) : []

  return <main className="network-page">
    <header className="network-heading"><div><h1>Job Network</h1><p>Explore how recent roles connect through responsibilities, skills, and titles.</p></div><div className="network-count"><strong>{nodes.length}</strong><span>recent roles</span></div></header>
    <section className="network-controls" aria-label="Job network controls">
      <div className="network-size" aria-label="Number of recent postings">{[60, 75, 90, 200].map((value) => <button key={value} type="button" aria-pressed={limit === value} onClick={() => { if (value !== limit) { setData(null); setLoading(true); setLimit(value) } }}>{value} jobs</button>)}</div>
      <input aria-label="Search jobs" placeholder="Search roles, companies, locations, skills…" value={search} onChange={(event) => setSearch(event.target.value)} />
      <select aria-label="Filter by category" value={category} onChange={(event) => setCategory(event.target.value)}><option value="">All categories</option>{options.categories.map((value) => <option value={value} key={value}>{categoryName(value)}</option>)}</select>
      <select aria-label="Filter by company" value={company} onChange={(event) => setCompany(event.target.value)}><option value="">All companies</option>{options.companies.map((value) => <option key={value}>{value}</option>)}</select>
      <select aria-label="Filter by location" value={location} onChange={(event) => setLocation(event.target.value)}><option value="">All locations</option>{options.locations.map((value) => <option key={value}>{value}</option>)}</select>
      <select aria-label="Filter by skill" value={skill} onChange={(event) => setSkill(event.target.value)}><option value="">All skills</option>{options.skills.map((value) => <option key={value}>{value}</option>)}</select>
    </section>
    <div className="network-body">
      <div className="network-primary">
        <div className="network-stage" ref={stageRef}>
          <div className="network-stage-top"><span className="network-live-dot" /> <span>{visibleNodes.length} visible roles · {visibleLinks.length} connections</span><div><button type="button" onClick={resetView} disabled={!webgl || graphError || !visibleNodes.length}>Reset camera</button><button type="button" onClick={toggleFullscreen} disabled={!webgl || graphError || !document.fullscreenEnabled}>{fullScreen ? 'Exit fullscreen' : 'Fullscreen'}</button></div></div>
          {loading && !data && <div className="network-state" role="status">Building your job network…</div>}
          {error && !data && <div className="network-state network-state-error"><p>{error}</p><button onClick={() => { setLoading(true); setRetry((value) => value + 1) }}>Retry</button></div>}
          {!loading && data && !nodes.length && <div className="network-state">No recent postings are available yet.</div>}
          {data && nodes.length > 0 && !visibleNodes.length && <div className="network-state">No roles match these filters. Try another search.</div>}
          {data && visibleNodes.length > 0 && (!webgl || graphError) && <div className="network-state network-fallback"><strong>3D view unavailable in this browser</strong><p>Explore the same jobs and connections in the role list beside the graph.</p></div>}
          {data && webgl && !graphError && visibleNodes.length > 0 && <div className="network-canvas" ref={canvasRef} aria-label="Interactive 3D job similarity graph" />}
          <div className="network-stage-bottom">Drag to rotate · Scroll to zoom · Select a node to explore</div>
        </div>
        <div className="network-note">Distances are approximate: this force layout reflects the strongest links, not exact similarity values. Scores combine role text, skills, and title signals; they are not match probabilities. {data?.mode === 'text fallback' ? 'Text comparison is in use while semantic embeddings are unavailable.' : 'Description similarity uses semantic embeddings.'}</div>
        <section className="network-legend" aria-label="Graph legend"><strong>LEGEND</strong><div>{Object.entries(COLORS).map(([key, color]) => <span key={key}><i style={{ background: color }} />{categoryName(key)}</span>)}</div><p>Brighter, thicker lines indicate stronger similarity. Only supported similarities above the threshold are connected.</p></section>
        <section className="network-results"><div className="network-section-title"><h2>Visible roles</h2><span>{visibleNodes.length} results</span></div><div className="network-role-list">{visibleNodes.slice(0, showAllResults ? undefined : 12).map((node) => <button type="button" key={node.id} className={selectedId === node.id ? 'active' : ''} onClick={() => focusNode(node.id)}><i style={{ background: colorFor(node.category) }} /><span><strong>{node.title}</strong><small>{node.company || 'Company not listed'} · {node.location || 'Location not listed'}</small></span><span aria-hidden="true">↗</span></button>)}</div>{visibleNodes.length > 12 && <button className="network-show-all" onClick={() => setShowAllResults((value) => !value)}>{showAllResults ? 'Show fewer roles' : `Show all ${visibleNodes.length} roles`}</button>}</section>
      </div>
      <aside className="network-panel" aria-label="Selected job information">
        {!selected && <div className="network-panel-empty"><span>◎</span><h2>Explore a role</h2><p>Select a node or a role from the list to see its closest connections.</p></div>}
        {selected && <><div className="network-panel-label">SELECTED ROLE</div><h2>{selected.title}</h2><p className="network-panel-company">{selected.company || 'Company not listed'}</p><dl className="network-meta"><div><dt>Category</dt><dd>{categoryName(selected.category)}</dd></div><div><dt>Location</dt><dd>{selected.location || 'Not listed'}</dd></div><div><dt>Posted</dt><dd>{selected.date_posted || 'Not listed'}</dd></div><div><dt>Salary</dt><dd>{salary(selected)}</dd></div></dl><div className="network-panel-actions"><button onClick={() => toggleCompare(selected.id)}>{comparison.includes(selected.id) ? 'Remove from compare' : 'Add to compare'}</button><a href={`/jobs?posting=${selected.id}`}>View details ↗</a>{selected.posting_url && <a href={selected.posting_url} target="_blank" rel="noreferrer">Apply ↗</a>}</div><h3>Technical skills</h3><div className="network-chips">{selected.skills?.length ? selected.skills.map((value) => <span key={value}>{value}</span>) : <p>None extracted from this posting.</p>}</div><h3>{selected.responsibilities ? 'Responsibilities' : 'Role highlights'}</h3><p className="network-responsibilities">{selected.responsibilities || selected.role_summary || 'No description was available.'}</p><h3>Closest connected roles</h3>{selectedLinks.length ? <div className="network-neighbours">{selectedLinks.map((link) => { const other = nodes.find((node) => node.id === (link.source === selected.id ? link.target : link.source)); return other && <button key={other.id} onClick={() => focusNode(other.id)}><strong>{other.title}</strong><small>Similarity score {link.score.toFixed(2)} · {other.company || 'Company not listed'}</small><em>{link.shared_skills.length ? `Shared skills: ${link.shared_skills.join(', ')}` : 'Related role text and title'}</em><em>Role text {link.description_similarity.toFixed(2)} · skills {link.skill_overlap.toFixed(2)} · title {link.title_similarity.toFixed(2)}</em></button> })}</div> : <p className="network-muted">No other recent role passed the connection threshold.</p>}</>}
      </aside>
    </div>
    <section className="network-comparison" aria-label="Compare two jobs"><div className="network-section-title"><div><span className="network-kicker">SIDE BY SIDE</span><h2>Compare roles</h2></div><span>{comparison.length}/2 selected</span></div>{comparedJobs.length === 0 ? <p className="network-muted">Select a role, then add it to the comparison. Repeat with a second role.</p> : <><div className="network-compare-grid">{comparedJobs.map((job) => <article key={job.id}><button className="network-compare-remove" onClick={() => toggleCompare(job.id)} aria-label={`Remove ${job.title}`}>×</button><h3>{job.title}</h3><p>{job.company || 'Company not listed'}</p><dl><dt>Salary</dt><dd>{salary(job)}</dd><dt>Skills</dt><dd>{job.skills?.length ? job.skills.join(', ') : 'None extracted'}</dd><dt>Responsibilities</dt><dd>{job.responsibilities || job.role_summary || 'Not listed'}</dd></dl></article>)}</div>{comparedJobs.length === 2 && <p className="network-shared">Shared skills: {sharedComparisonSkills.length ? sharedComparisonSkills.join(', ') : 'none extracted'}</p>}</>}</section>
  </main>
}
