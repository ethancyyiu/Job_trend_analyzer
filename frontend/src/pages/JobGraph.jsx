import { useEffect, useMemo, useRef, useState } from 'react'
import axios from 'axios'
import './JobGraph.css'

const API_BASE = import.meta.env.VITE_API_URL || ''
const EMPTY = []
const COLORS = {
  'software engineer': '#087eaa',
  'data engineer': '#7259c5',
  'machine learning engineer': '#cc7130',
  'data scientist': '#ca4f89',
  'data analyst': '#258967',
  others: '#a77b16',
}
const categoryName = (category) => category && category !== 'others' ? category : 'Other roles'
const colorFor = (category) => COLORS[category] || COLORS.others
const COMMON_WORDS = new Set('about and are can for from have including into our role team that the their them this with will work you your'.split(' '))
const tokens = (value) => new Set((String(value || '').toLowerCase().match(/[a-z][a-z0-9+#]{2,}/g) || []).filter((word) => !COMMON_WORDS.has(word)))
const overlap = (left, right) => {
  if (!left.size || !right.size) return 0
  let shared = 0
  for (const word of left) if (right.has(word)) shared++
  return shared / (left.size + right.size - shared)
}
const balanceSparseGraph = (payload) => {
  if (payload.mode === 'local-encoder') return payload
  const { nodes, links } = payload
  if (nodes.length < 2) return payload
  const index = new Map(nodes.map((node, i) => [String(node.id), i]))
  const degrees = nodes.map(() => 0)
  const used = new Set()
  const keptLinks = links.filter((link) => !link.bridge)
  const register = (link) => {
    const i = index.get(String(link.source)), j = index.get(String(link.target))
    if (i == null || j == null) return
    degrees[i]++
    degrees[j]++
    used.add(`${Math.min(i, j)}:${Math.max(i, j)}`)
  }
  keptLinks.forEach(register)
  const target = Math.ceil(.7 * nodes.length)
  let connected = degrees.filter(Boolean).length
  for (const link of links.filter((item) => item.bridge).sort((a, b) => b.score - a.score)) {
    if (connected >= target) break
    const i = index.get(String(link.source)), j = index.get(String(link.target))
    if (i == null || j == null || degrees[i] >= 5 || degrees[j] >= 5 || (degrees[i] && degrees[j])
        || link.score < .05 || !(link.shared_skills?.length || link.title_similarity >= .2
          || link.description_similarity >= (payload.mode === 'semantic' ? .55 : .22))) continue
    connected += Number(degrees[i] === 0) + Number(degrees[j] === 0)
    register(link)
    keptLinks.push(link)
  }
  if (connected >= target) return { ...payload, links: keptLinks }
  const features = nodes.map((node) => ({
    title: tokens(node.title),
    summary: tokens(node.role_summary || node.responsibilities),
    skills: new Map((node.skills || []).filter((skill) => typeof skill === 'string' && skill.trim()).map((skill) => [skill.trim().toLowerCase(), skill.trim()])),
  }))
  const pairs = []
  for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
    if (used.has(`${i}:${j}`)) continue
    const left = features[i], right = features[j]
    const sharedSkills = [...left.skills.keys()].filter((skill) => right.skills.has(skill))
    const description = overlap(left.summary, right.summary)
    const skill = sharedSkills.length ? sharedSkills.length / (left.skills.size + right.skills.size - sharedSkills.length) : 0
    const title = overlap(left.title, right.title)
    const score = .5 * description + .3 * skill + .2 * title
    if (score >= .03 && (sharedSkills.length || title >= .2 || description >= .12))
      pairs.push({ i, j, description, skill, title, sharedSkills: sharedSkills.map((key) => left.skills.get(key)), score })
  }
  pairs.sort((a, b) => b.score - a.score || Number(nodes[b.i].category === nodes[b.j].category) - Number(nodes[a.i].category === nodes[a.j].category))
  const added = []
  for (const pair of pairs) {
    if (connected >= target) break
    const { i, j } = pair
    const key = `${i}:${j}`
    if (used.has(key) || degrees[i] >= 5 || degrees[j] >= 5 || (degrees[i] && degrees[j])) continue
    connected += Number(degrees[i] === 0) + Number(degrees[j] === 0)
    degrees[i]++
    degrees[j]++
    used.add(key)
    added.push({ source: nodes[i].id, target: nodes[j].id, score: Number(pair.score.toFixed(3)),
      description_similarity: pair.description, skill_overlap: pair.skill, title_similarity: pair.title,
      shared_skills: pair.sharedSkills, bridge: true })
  }
  return { ...payload, links: [...keptLinks, ...added], localLinks: added.length }
}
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
const fitAll = (graph) => {
  graph.zoomToFit(0, 55)
  const camera = graph.cameraPosition()
  const target = graph.controls().target
  const dx = camera.x - target.x, dy = camera.y - target.y, dz = camera.z - target.z
  graph.cameraPosition({ x: target.x + dx * 1.08, y: target.y + dy * 1.08, z: target.z + dz * 1.08 }, target, 0)
  return Math.hypot(dx, dy, dz) * 1.08
}

export default function JobGraph() {
  const [limit, setLimit] = useState(60)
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
  const [graphReady, setGraphReady] = useState(false)
  const [zoomLevel, setZoomLevel] = useState(50)
  const [reducedMotion] = useState(() => window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  const canvasRef = useRef(null)
  const stageRef = useRef(null)
  const graphRef = useRef(null)
  const graphModuleRef = useRef(null)
  const visibleGraphRef = useRef({ nodes: EMPTY, links: EMPTY })
  const baseDistanceRef = useRef(null)
  const highlightRef = useRef({ selectedId: null, neighbours: new Set() })

  useEffect(() => {
    const controller = new AbortController()
    if (webgl && !graphModuleRef.current) {
      graphModuleRef.current = import('3d-force-graph')
      graphModuleRef.current.catch(() => {})
    }
    axios.get(`${API_BASE}/job-graph`, { params: { limit, v: 9 }, signal: controller.signal })
      .then((response) => { setData(balanceSparseGraph(response.data)); setError(''); setSelectedId(null); setComparison([]) })
      .catch((requestError) => { if (requestError.code !== 'ERR_CANCELED') setError('The job network could not be loaded. Please try again.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [limit, retry, webgl])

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
    visibleGraphRef.current = { nodes: visibleNodes, links: visibleLinks }
    if (graphRef.current) graphRef.current.graphData({ nodes: visibleNodes.map((node) => data?.layout === 'umap-3d' ? { ...node, fx: node.x, fy: node.y, fz: node.z } : { ...node }), links: visibleLinks.map((link) => ({ ...link })) })
  }, [visibleNodes, visibleLinks, data])
  useEffect(() => {
    const element = canvasRef.current
    if (!webgl || !data?.nodes.length || !element) return undefined
    let graph
    let observer
    let syncZoom
    let fitFrame
    let cancelled = false
    graphModuleRef.current.then(({ default: ForceGraph3D }) => {
      if (cancelled) return
      try {
        graph = new ForceGraph3D(element, { controlType: 'orbit', rendererConfig: { antialias: false, alpha: true } })
        graphRef.current = graph
        baseDistanceRef.current = null
        let fitted = false
        syncZoom = () => {
          if (!baseDistanceRef.current) return
          const camera = graph.cameraPosition()
          const target = graph.controls().target
          const distance = Math.hypot(camera.x - target.x, camera.y - target.y, camera.z - target.z)
          const level = Math.max(0, Math.min(100, Math.round(50 + 25 * Math.log2(baseDistanceRef.current / distance))))
          setZoomLevel((current) => Math.abs(current - level) >= 2 ? level : current)
        }
        graph.backgroundColor('rgba(0, 0, 0, 0)').showNavInfo(false)
          .nodeId('id').nodeLabel((node) => `${escapeHtml(node.title)}<br>${escapeHtml(node.company || 'Company not listed')}`)
          .nodeColor((node) => {
            const { selectedId: current, neighbours: nearby } = highlightRef.current
            return current && node.id !== current && !nearby.has(node.id) ? '#cebf91' : node.id === current ? '#514326' : colorFor(node.category)
          })
          .nodeRelSize(limit === 200 ? 4.5 : 5.5).nodeVal((node) => node.id === highlightRef.current.selectedId ? 8 : 5)
          .nodeOpacity(.96).nodeResolution(6)
          .linkColor((link) => {
            const { selectedId: current } = highlightRef.current
            return current && link.source.id !== current && link.target.id !== current ? '#e1d3aa' : link.bridge ? '#bbaa82' : link.score >= data.threshold + .2 ? '#a47935' : '#c8ab71'
          })
          .linkWidth((link) => link.bridge ? .55 : .65 + 2.8 * Math.max(0, (link.score - data.threshold) / (1 - data.threshold))).linkOpacity(.75)
          .onNodeClick((node) => {
            setSelectedId(node.id)
            aimAt(graph, node, reducedMotion)
          })
          .warmupTicks(data.layout === 'umap-3d' ? 1 : 45).cooldownTicks(0)
          .onEngineStop(() => {
            if (fitted) return
            fitted = true
            fitFrame = window.requestAnimationFrame(() => {
              if (cancelled) return
              baseDistanceRef.current = fitAll(graph)
              setZoomLevel(50)
              setGraphReady(true)
            })
          })
        graph.d3Force('charge').strength(-105)
        graph.d3Force('link').distance((link) => 170 - link.score * 145)
        const resize = () => graph.width(element.clientWidth).height(element.clientHeight)
        observer = new ResizeObserver(resize)
        observer.observe(element)
        resize()
        if (graph.renderer) graph.renderer().setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25))
        graph.controls().addEventListener('change', syncZoom)
        const visible = visibleGraphRef.current
        if (data.layout === 'umap-3d') fitted = true
        graph.graphData({ nodes: visible.nodes.map((node) => data.layout === 'umap-3d' ? { ...node, fx: node.x, fy: node.y, fz: node.z } : { ...node }), links: visible.links.map((link) => ({ ...link })) })
        if (data.layout === 'umap-3d') {
          fitFrame = window.requestAnimationFrame(() => {
            if (cancelled) return
            baseDistanceRef.current = fitAll(graph)
            setZoomLevel(50)
            setGraphReady(true)
          })
        }
      } catch (setupError) {
        console.warn('Job graph could not initialize', setupError)
        setGraphError(true)
      }
    }).catch((loadError) => { console.warn('Job graph library could not load', loadError); setGraphError(true) })
    return () => {
      cancelled = true
      if (fitFrame) window.cancelAnimationFrame(fitFrame)
      observer?.disconnect()
      if (graph && syncZoom) graph.controls().removeEventListener('change', syncZoom)
      graph?.pauseAnimation()
      graph?._destructor?.()
      if (graphRef.current === graph) graphRef.current = null
      element.replaceChildren()
    }
  }, [data, webgl, reducedMotion, limit])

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
  const setZoom = (value) => {
    const graph = graphRef.current
    if (!graph) return
    const level = Math.max(0, Math.min(100, Number(value)))
    const camera = graph.cameraPosition()
    const target = graph.controls().target
    const dx = camera.x - target.x, dy = camera.y - target.y, dz = camera.z - target.z
    const distance = Math.hypot(dx, dy, dz) || 1
    baseDistanceRef.current ||= distance
    const nextDistance = baseDistanceRef.current / 2 ** ((level - 50) / 25)
    graph.cameraPosition({ x: target.x + dx * nextDistance / distance, y: target.y + dy * nextDistance / distance, z: target.z + dz * nextDistance / distance }, target, 0)
    setZoomLevel(level)
  }
  const resetView = () => {
    setSelectedId(null)
    const graph = graphRef.current
    if (!graph) return
    baseDistanceRef.current = fitAll(graph)
    setZoomLevel(50)
  }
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
      <div className="network-size" aria-label="Number of recent postings">{[60, 75, 90, 200].map((value) => <button key={value} type="button" aria-pressed={limit === value} onClick={() => { if (value !== limit) { setData(null); setLoading(true); setGraphReady(false); setLimit(value) } }}>{value} jobs</button>)}</div>
      <input aria-label="Search jobs" placeholder="Search roles, companies, locations, skills…" value={search} onChange={(event) => setSearch(event.target.value)} />
      <select aria-label="Filter by category" value={category} onChange={(event) => setCategory(event.target.value)}><option value="">All categories</option>{options.categories.map((value) => <option value={value} key={value}>{categoryName(value)}</option>)}</select>
      <select aria-label="Filter by company" value={company} onChange={(event) => setCompany(event.target.value)}><option value="">All companies</option>{options.companies.map((value) => <option key={value}>{value}</option>)}</select>
      <select aria-label="Filter by location" value={location} onChange={(event) => setLocation(event.target.value)}><option value="">All locations</option>{options.locations.map((value) => <option key={value}>{value}</option>)}</select>
      <select aria-label="Filter by skill" value={skill} onChange={(event) => setSkill(event.target.value)}><option value="">All skills</option>{options.skills.map((value) => <option key={value}>{value}</option>)}</select>
    </section>
    <div className="network-body">
      <div className="network-primary">
        <div className="network-stage" ref={stageRef}>
          <div className="network-stage-top"><span className="network-live-dot" /> <span>{visibleNodes.length} roles · {visibleLinks.length} links</span><div><button type="button" onClick={resetView} disabled={!graphReady || !visibleNodes.length}>Reset camera</button><button type="button" onClick={toggleFullscreen} disabled={!graphReady || !document.fullscreenEnabled}>{fullScreen ? 'Exit fullscreen' : 'Fullscreen'}</button></div></div>
          {(loading && !data || data && webgl && !graphError && nodes.length > 0 && !graphReady) && <div className="network-state" role="status">Building your job network…</div>}
          {error && !data && <div className="network-state network-state-error"><p>{error}</p><button onClick={() => { setLoading(true); setRetry((value) => value + 1) }}>Retry</button></div>}
          {!loading && data && !nodes.length && <div className="network-state">No recent postings are available yet.</div>}
          {data && nodes.length > 0 && !visibleNodes.length && <div className="network-state">No roles match these filters. Try another search.</div>}
          {data && visibleNodes.length > 0 && (!webgl || graphError) && <div className="network-state network-fallback"><strong>3D view unavailable in this browser</strong><p>Explore the same jobs and connections in the role list beside the graph.</p></div>}
          {data && webgl && !graphError && nodes.length > 0 && <div className={`network-canvas${graphReady ? ' ready' : ''}`} ref={canvasRef} aria-label="Interactive 3D job similarity graph" />}
          {data && webgl && !graphError && graphReady && nodes.length > 0 && <div className="network-zoom" aria-label="Graph zoom controls"><button type="button" aria-label="Zoom in" onClick={() => setZoom(zoomLevel + 10)}>+</button><span className="network-zoom-track"><input type="range" min="0" max="100" value={zoomLevel} aria-label="Graph zoom level" onChange={(event) => setZoom(event.target.value)} /></span><button type="button" aria-label="Zoom out" onClick={() => setZoom(zoomLevel - 10)}>−</button></div>}
          <div className="network-stage-bottom">Drag to rotate · Scroll to zoom · Select a node to explore</div>
        </div>
        <div className="network-note">{data?.mode === 'local-encoder' ? `Links use measured ${data.model_id?.startsWith('market-pulse/') ? 'Market Pulse encoder' : 'BGE-small'} embedding cosine. ${data.layout === 'umap-3d' ? 'The fixed 3D projection preserves some neighbours but its distances are approximate.' : 'The force layout is approximate.'} Cosine is not a match probability.` : <>Distances are approximate: this force layout reflects the strongest links, not exact similarity values. Scores combine role text, skills, and title signals; they are not match probabilities. {data?.localLinks ? 'Some thin links use local text overlap because the API returned a sparse graph.' : data?.mode === 'text fallback' ? 'Text comparison is in use while semantic embeddings are unavailable.' : 'Description similarity uses semantic embeddings.'}</>}</div>
        <section className="network-legend" aria-label="Graph legend"><strong>LEGEND</strong><div>{Object.entries(COLORS).map(([key, color]) => <span key={key}><i style={{ background: color }} />{categoryName(key)}</span>)}</div><p>Darker, thicker lines indicate stronger similarity. Thin, pale lines show weaker supported matches for isolated roles. Roles without a useful match stay unconnected; filters can hide links.</p></section>
        <section className="network-results"><div className="network-section-title"><h2>Visible roles</h2><span>{visibleNodes.length} results</span></div><div className="network-role-list">{visibleNodes.slice(0, showAllResults ? undefined : 12).map((node) => <button type="button" key={node.id} className={selectedId === node.id ? 'active' : ''} onClick={() => focusNode(node.id)}><i style={{ background: colorFor(node.category) }} /><span><strong>{node.title}</strong><small>{node.company || 'Company not listed'} · {node.location || 'Location not listed'}</small></span><span aria-hidden="true">↗</span></button>)}</div>{visibleNodes.length > 12 && <button className="network-show-all" onClick={() => setShowAllResults((value) => !value)}>{showAllResults ? 'Show fewer roles' : `Show all ${visibleNodes.length} roles`}</button>}</section>
      </div>
      <aside className="network-panel" aria-label="Selected job information">
        {!selected && <div className="network-panel-empty"><span>◎</span><h2>Explore a role</h2><p>Select a node or a role from the list to see its closest connections.</p></div>}
        {selected && <><div className="network-panel-label">SELECTED ROLE</div><h2>{selected.title}</h2><p className="network-panel-company">{selected.company || 'Company not listed'}</p><dl className="network-meta"><div><dt>Category</dt><dd>{categoryName(selected.category)}</dd></div><div><dt>Location</dt><dd>{selected.location || 'Not listed'}</dd></div><div><dt>Posted</dt><dd>{selected.date_posted || 'Not listed'}</dd></div><div><dt>Salary</dt><dd>{salary(selected)}</dd></div></dl><div className="network-panel-actions"><button onClick={() => toggleCompare(selected.id)}>{comparison.includes(selected.id) ? 'Remove from compare' : 'Add to compare'}</button><a href={`/jobs?posting=${selected.id}`}>View details ↗</a>{selected.posting_url && <a href={selected.posting_url} target="_blank" rel="noreferrer">Apply ↗</a>}</div><h3>Technical skills</h3><div className="network-chips">{selected.skills?.length ? selected.skills.map((value) => <span key={value}>{value}</span>) : <p>None extracted from this posting.</p>}</div><h3>{selected.responsibilities ? 'Responsibilities' : 'Role highlights'}</h3><p className="network-responsibilities">{selected.responsibilities || selected.role_summary || 'No description was available.'}</p><h3>Closest connected roles</h3>{selectedLinks.length ? <div className="network-neighbours">{selectedLinks.map((link) => { const other = nodes.find((node) => node.id === (link.source === selected.id ? link.target : link.source)); return other && <button key={other.id} onClick={() => focusNode(other.id)}><strong>{other.title}</strong><small>Similarity score {link.score.toFixed(2)} · {other.company || 'Company not listed'}{link.bridge ? ' · weak match' : ''}</small><em>{link.shared_skills.length ? `Shared skills: ${link.shared_skills.join(', ')}` : link.bridge ? 'Closest available role; little shared evidence' : 'Related role text and title'}</em><em>Role text {link.description_similarity.toFixed(2)} · skills {link.skill_overlap.toFixed(2)} · title {link.title_similarity.toFixed(2)}</em></button> })}</div> : <p className="network-muted">No connected roles are available.</p>}</>}
      </aside>
    </div>
    <section className="network-comparison" aria-label="Compare two jobs"><div className="network-section-title"><div><span className="network-kicker">SIDE BY SIDE</span><h2>Compare roles</h2></div><span>{comparison.length}/2 selected</span></div>{comparedJobs.length === 0 ? <p className="network-muted">Select a role, then add it to the comparison. Repeat with a second role.</p> : <><div className="network-compare-grid">{comparedJobs.map((job) => <article key={job.id}><button className="network-compare-remove" onClick={() => toggleCompare(job.id)} aria-label={`Remove ${job.title}`}>×</button><h3>{job.title}</h3><p>{job.company || 'Company not listed'}</p><dl><dt>Salary</dt><dd>{salary(job)}</dd><dt>Skills</dt><dd>{job.skills?.length ? job.skills.join(', ') : 'None extracted'}</dd><dt>Responsibilities</dt><dd>{job.responsibilities || job.role_summary || 'Not listed'}</dd></dl></article>)}</div>{comparedJobs.length === 2 && <p className="network-shared">Shared skills: {sharedComparisonSkills.length ? sharedComparisonSkills.join(', ') : 'none extracted'}</p>}</>}</section>
  </main>
}
