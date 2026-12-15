import { useEffect, useId, useRef, useState } from 'react';
import { cultureTypes, lifecycleLabels, syringeLabels, type Culture } from './cultureTypes';
import { IconLink } from '../IconLink';
import { recordPhoto } from '../linkPhotos';
import agar from '../assets/lineage-agar.webp';
import liquid from '../assets/lineage-liquid.webp';
import syringe from '../assets/lineage-syringe.webp';
import spawn from '../assets/lineage-spawn.webp';
import container from '../assets/lineage-container.webp';
import fruiting from '../assets/lineage-fruiting.webp';
import spores from '../assets/sidebar-spore-prints.webp';
import slant from '../assets/spores-slants.webp';
import './lineage.css';

export type LineageRecord = Pick<Culture, 'id' | 'code' | 'name' | 'lifecycle' | 'archived_at' | 'strain_id'> & {
  kind: 'culture' | 'container'; syringe_content?: Culture['syringe_content'];
  culture_type?: Culture['culture_type'] | null; form?: string | null;
};
export type LineageNode = LineageRecord & {
  culture_type: Culture['culture_type'] | null;
  form: string | null; material_date: string; created_at: string; photo_id: string | null;
  strain_name: string; origin: string | null; batch_code: string | null;
  deleted_source_count?: number;
};
export type LineageEdge = { id: string; child_id: string; source_id: string; recorded_at: string;
  certainty: 'confirmed' | 'possible'; evidence: string; corrected_from?: string | null;
  correction_reason?: string | null; corrected_at?: string | null };
type RecordEvent = { record_id: string; event_id: string; happened_on: string; action: string;
  value: Culture['lifecycle'] | null; details: string };
export type LineageGraph = {
  focus: string; nodes: LineageNode[]; edges: LineageEdge[]; limited: boolean;
  events: RecordEvent[]; events_limited: boolean;
};

export const focusLink = (id: string) => '#/lineage?culture=' + encodeURIComponent(id);
export const recordLink = (node: LineageRecord) => node.kind === 'container'
  ? '#/grows?container=' + encodeURIComponent(node.id) : '#/cultures?record=' + encodeURIComponent(node.id);
export const recordLabel = (node: LineageRecord) =>
  node.code + ' \u00b7 ' + node.name + (node.archived_at ? ' \u00b7 Archived' : '');

function material(node: LineageNode) {
  if (node.kind === 'container') return 'Fruiting container';
  if (node.syringe_content) return syringeLabels[node.syringe_content];
  return node.culture_type ? cultureTypes[node.culture_type] : 'Culture';
}

function lifecycle(node: LineageNode, state = node.lifecycle) {
  return node.kind === 'container' && state === 'ready' ? 'Ready to fruit' : lifecycleLabels[state];
}

const artwork = { agar, liquid, spawn, spores, slant };
function imageFor(node: LineageNode) {
  if (node.kind === 'container') return ['pinning', 'fruiting'].includes(node.lifecycle) ? fruiting : container;
  if (node.form?.toLowerCase() === 'syringe') return syringe;
  return artwork[node.culture_type ?? 'agar'];
}

const dateFormat = new Intl.DateTimeFormat(undefined, { month: 'short', day: '2-digit', year: 'numeric' });
function displayDate(value: string) {
  return dateFormat.format(new Date(value.length === 10 ? value + 'T00:00:00' : value));
}

function RecordPicture({ node, decorative = false }: { node: LineageNode; decorative?: boolean }) {
  const [failed, setFailed] = useState(false);
  const real = !!node.photo_id && !failed;
  return <img className={'lineage-picture' + (real ? ' attached' : '')}
    src={real ? '/api/v1/culture-photos/' + node.photo_id + '?thumbnail=true' : imageFor(node)}
    alt={decorative ? '' : real ? 'Record photo' : 'Representative ' + material(node).toLowerCase() + ' image'}
    onError={real ? () => setFailed(true) : undefined} loading="lazy" draggable={false} />;
}

const cardWidth = 136;
const cardHeight = 150;
const horizontalGap = 43;
const verticalGap = 20;
const padding = 16;
const headingHeight = 61;
type Position = { x: number; y: number; layer: number };

function graphLayout(graph: LineageGraph, vertical: boolean) {
  const parents = new Map(graph.nodes.map(node => [node.id, 0]));
  const children = new Map(graph.nodes.map(node => [node.id, [] as string[]]));
  for (const edge of graph.edges) {
    parents.set(edge.child_id, (parents.get(edge.child_id) ?? 0) + 1);
    children.get(edge.source_id)?.push(edge.child_id);
  }
  const layers = new Map(graph.nodes.map(node => [node.id, 0]));
  const ordered = graph.nodes.filter(node => parents.get(node.id) === 0).map(node => node.id);
  // Use the longest path so every direct or indirect ancestor precedes its derivatives.
  for (const id of ordered) {
    for (const child of children.get(id) ?? []) {
      layers.set(child, Math.max(layers.get(child) ?? 0, layers.get(id)! + 1));
      const remaining = parents.get(child)! - 1;
      parents.set(child, remaining);
      if (remaining === 0) ordered.push(child);
    }
  }
  const groups: LineageNode[][] = [];
  for (const node of graph.nodes) (groups[layers.get(node.id)!] ??= []).push(node);

  const largest = Math.max(...groups.map(group => group.length));
  const width = 2 * padding + (vertical
    ? largest * cardWidth + (largest - 1) * horizontalGap
    : groups.length * cardWidth + (groups.length - 1) * horizontalGap);
  const height = headingHeight + padding + (vertical
    ? groups.length * cardHeight + (groups.length - 1) * (verticalGap + 30)
    : largest * cardHeight + (largest - 1) * verticalGap);
  const positions = new Map<string, Position>();
  const headings = groups.map((group, layer) => {
    const names = [...new Set(group.map(material))];
    const title = layer === 0 && groups.length > 1 ? (group.length > 1 ? 'Source records' : 'Source record')
      : names.length === 1 ? names[0] : 'Related records';
    const labelY = vertical ? headingHeight - 36 + layer * (cardHeight + verticalGap + 30) : 14;
    const labelX = vertical ? width / 2 : padding + layer * (cardWidth + horizontalGap) + cardWidth / 2;
    group.forEach((node, row) => positions.set(node.id, {
      x: vertical ? padding + ((largest - group.length) / 2 + row) * (cardWidth + horizontalGap)
        : padding + layer * (cardWidth + horizontalGap),
      y: vertical ? headingHeight + layer * (cardHeight + verticalGap + 30)
        : headingHeight + ((largest - group.length) / 2 + row) * (cardHeight + verticalGap),
      layer,
    }));
    return { title, x: labelX, y: labelY };
  });
  return { positions, headings, width, height };
}

function edgePath(source: Position, child: Position, vertical: boolean) {
  if (vertical) {
    const x1 = source.x + cardWidth / 2, x2 = child.x + cardWidth / 2;
    const y1 = source.y + cardHeight, y2 = child.y - 4;
    if (child.layer - source.layer > 1) return 'M' + x1 + ',' + y1 + ' v16 H6 V' + (y2 - 14) + ' H' + x2 + ' V' + y2;
    const mid = (y1 + y2) / 2;
    return 'M' + x1 + ',' + y1 + ' C' + x1 + ',' + mid + ' ' + x2 + ',' + mid + ' ' + x2 + ',' + y2;
  }
  const x1 = source.x + cardWidth, x2 = child.x - 4;
  const y1 = source.y + cardHeight / 2, y2 = child.y + cardHeight / 2;
  if (child.layer - source.layer > 1) return 'M' + x1 + ',' + y1 + ' h14 V49 H' + (x2 - 12) + ' V' + y2 + ' H' + x2;
  const mid = (x1 + x2) / 2;
  return 'M' + x1 + ',' + y1 + ' C' + mid + ',' + y1 + ' ' + mid + ',' + y2 + ' ' + x2 + ',' + y2;
}

export function LineageDiagram({ graph, selectedId, onFocus }: { graph: LineageGraph; selectedId: string; onFocus: (id: string) => void }) {
  const marker = useId();
  const canvas = useRef<HTMLDivElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const [vertical, setVertical] = useState(false);
  const [available, setAvailable] = useState(0);
  const [zoom, setZoom] = useState('auto');
  const [fullscreen, setFullscreen] = useState(false);
  const [fullscreenError, setFullscreenError] = useState(false);
  const { positions, headings, width, height } = graphLayout(graph, vertical);

  useEffect(() => {
    const region = viewport.current;
    if (!region) return;
    const observer = new ResizeObserver(() => setAvailable(region.clientWidth));
    observer.observe(region);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const change = () => setFullscreen(document.fullscreenElement === canvas.current);
    document.addEventListener('fullscreenchange', change);
    return () => document.removeEventListener('fullscreenchange', change);
  }, []);

  const fitWidth = Math.min(1, (available || width) / width);
  const fit = Math.min(fitWidth, (fullscreen ? window.innerHeight - 125 : 440) / height);
  const scale = zoom === 'auto' ? Math.max(.70, fitWidth) : zoom === 'fit' ? Math.max(.2, fit) : Number(zoom);
  async function toggleFullscreen() {
    setFullscreenError(false);
    try {
      if (fullscreen) await document.exitFullscreen();
      else await canvas.current?.requestFullscreen();
    } catch {
      setFullscreenError(true);
    }
  }

  return <div className="lineage-graph" ref={canvas}>
    <div className="lineage-graph-toolbar">
      <p className="lineage-key"><span className="confirmed">Confirmed</span><span className="possible">Possible</span></p>
      <div className="lineage-view-options">
        <select aria-label="Lineage layout" value={vertical ? 'vertical' : 'horizontal'}
          onChange={event => setVertical(event.target.value === 'vertical')}>
          <option value="horizontal">Layout: Left to right</option><option value="vertical">Layout: Top to bottom</option>
        </select>
        <button type="button" className="secondary" onClick={() => {
          setZoom('fit');
          viewport.current?.scrollTo(0, 0);
        }}>Fit to View</button>
        <select aria-label="Lineage zoom" value={zoom} onChange={event => setZoom(event.target.value)}>
          <option value="auto">Auto ({Math.round(Math.max(.70, fitWidth) * 100)}%)</option>
          <option value="fit">Fit ({Math.round(Math.max(.2, fit) * 100)}%)</option>
          <option value=".5">50%</option><option value=".75">75%</option>
          <option value="1">100%</option><option value="1.25">125%</option><option value="1.5">150%</option>
        </select>
        <button type="button" className="secondary" onClick={() => void toggleFullscreen()}>
          {fullscreen ? 'Exit full screen' : 'Full screen'}
        </button>
      </div>
    </div>
    {fullscreenError && <p className="muted" role="status">Full screen is unavailable in this browser.</p>}
    <div className="lineage-diagram" ref={viewport} role="region" aria-label="Scrollable lineage graph" tabIndex={0}>
      <div className="lineage-graph-size" style={{ width: width * scale, height: height * scale }}>
        <div className="lineage-graph-layout" style={{ width, height, transform: 'scale(' + scale + ')' }}>
          <svg width={width} height={height} aria-hidden="true">
            <defs>{(['confirmed', 'possible'] as const).map(certainty =>
              <marker key={certainty} id={marker + certainty} markerWidth={7} markerHeight={7} refX={7} refY={3.5} orient="auto">
                <path d="M0 0 L7 3.5 L0 7 Z" className={'lineage-arrow ' + certainty} />
              </marker>)}</defs>
            {graph.edges.map(edge => <path key={edge.id} className={'lineage-edge ' + edge.certainty}
              d={edgePath(positions.get(edge.source_id)!, positions.get(edge.child_id)!, vertical)}
              markerEnd={'url(#' + marker + edge.certainty + ')'} />)}
          </svg>
          {headings.map((heading, index) => <span className="lineage-layer" key={index}
            style={{ left: heading.x, top: heading.y }}>{heading.title}</span>)}
          {graph.nodes.map(node => {
            const { x, y } = positions.get(node.id)!;
            const focused = node.id === selectedId;
            return <button type="button" key={node.id}
              className={'lineage-node' + (focused ? ' focused' : '')}
              style={{ left: x, top: y, width: cardWidth, height: cardHeight }}
              onClick={() => onFocus(node.id)} aria-current={focused ? 'true' : undefined}
              aria-label={recordLabel(node)} title={recordLabel(node) + ' \u00b7 ' + material(node)}>
              <RecordPicture key={node.photo_id ?? node.id} node={node} />
              <strong>{node.code}</strong><span className="lineage-node-name">{node.name}</span>
              <span className="lineage-node-state">{node.archived_at ? 'Archived' : lifecycle(node)}</span>
              <time dateTime={node.material_date}>{displayDate(node.material_date)}</time>
            </button>;
          })}
        </div>
      </div>
    </div>
  </div>;
}

const tabs = ['Lineage Timeline', 'Transfers & Derivatives', 'Provenance Notes', 'Metrics'] as const;
const eventLabels: Record<string, string> = {
  lifecycle: 'Status changed', archive: 'Archived', restore: 'Restored',
  observation: 'Observation recorded', harvest: 'Harvest recorded', harvest_correction: 'Harvest corrected',
};
const certaintyLabel = (edge: LineageEdge) => edge.certainty === 'confirmed' ? 'Confirmed' : 'Possible';

function Timeline({ graph, nodes }: { graph: LineageGraph; nodes: Map<string, LineageNode> }) {
  const rows = [
    ...graph.nodes.map(node => ({
      id: 'registered-' + node.id, date: node.created_at, node,
      event: node.kind === 'container' ? 'Container registered' : 'Culture registered', detail: node.name,
    })),
    ...graph.edges.map(edge => ({
      id: edge.id, date: edge.recorded_at, node: nodes.get(edge.child_id)!,
      event: certaintyLabel(edge) + ' source linked',
      detail: [nodes.get(edge.source_id)!.code, edge.evidence].filter(Boolean).join(' \u00b7 '),
    })),
    ...graph.events.map(event => {
      const node = nodes.get(event.record_id)!;
      return {
        id: node.id + '-' + event.event_id, date: event.happened_on, node,
        event: eventLabels[event.action] ?? event.action,
        detail: [event.action === 'lifecycle' && event.value ? lifecycle(node, event.value) : '', event.details]
          .filter(Boolean).join(' \u00b7 '),
      };
    }),
  ].sort((a, b) => displaySortTime(a.date) - displaySortTime(b.date));
  return <>
    {graph.events_limited && <p className="lineage-tab-note muted">Showing the latest 400 record events. Open a record for its full history.</p>}
    <div className="table-scroll lineage-table" role="region" aria-label="Lineage timeline table" tabIndex={0}>
      <table><thead><tr>{['Date', 'Event', 'Record ID', 'Stage', 'Details'].map(title =>
        <th scope="col" key={title}>{title}</th>)}</tr></thead>
        <tbody>{rows.map(row => <tr key={row.id}>
          <td className="lineage-timeline-date"><time dateTime={row.date}>{displayDate(row.date)}</time></td>
          <td><span className="lineage-event"><RecordPicture node={row.node} decorative />{row.event}</span></td>
          <td><IconLink href={recordLink(row.node)} label={row.node.code} photo={recordPhoto(row.node)} caption /></td>
          <td><span className="lineage-stage" data-material={row.node.culture_type ?? 'container'}>{material(row.node)}</span></td>
          <td className="preserve-text">{row.detail || '\u2014'}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </>;
}

function displaySortTime(value: string) {
  return Date.parse(value.length === 10 ? value + 'T00:00:00' : value);
}

function Provenance({ graph, nodes }: { graph: LineageGraph; nodes: Map<string, LineageNode> }) {
  const entries = [
    ...graph.nodes.filter(node => node.origin || node.batch_code).map(node => ({
      id: node.id, title: node.name, node,
      text: [node.origin, node.batch_code ? 'Grow batch ' + node.batch_code : ''].filter(Boolean).join(' \u00b7 '),
    })),
    ...graph.edges.filter(edge => edge.evidence).map(edge => ({
      id: edge.id,
      title: nodes.get(edge.source_id)!.code + ' \u2192 ' + nodes.get(edge.child_id)!.code,
      node: nodes.get(edge.child_id)!, text: edge.evidence,
    })),
  ];
  return entries.length ? <ul className="lineage-notes">{entries.map(entry => <li key={entry.id}>
    <IconLink href={recordLink(entry.node)} label={entry.title} photo={recordPhoto(entry.node)} caption />
    <p className="preserve-text">{entry.text}</p>
  </li>)}</ul> : <p className="lineage-tab-note">No provenance notes recorded.</p>;
}

export function LineageTabs({ graph, onCorrectSource }: { graph: LineageGraph; onCorrectSource?: (edge: LineageEdge) => void }) {
  const id = useId();
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);
  const [selected, setSelected] = useState(0);
  const nodes = new Map(graph.nodes.map(node => [node.id, node]));
  return <div className="lineage-tabs">
    <div className="lineage-tab-list" role="tablist" aria-label="Lineage details">
      {tabs.map((tab, index) => <button key={tab} type="button" id={id + '-tab-' + index} role="tab"
        ref={element => { buttons.current[index] = element; }} aria-selected={selected === index}
        tabIndex={selected === index ? 0 : -1} aria-controls={id + '-panel-' + index}
        onClick={() => setSelected(index)} onKeyDown={event => {
          const next = event.key === 'ArrowRight' ? (index + 1) % tabs.length
            : event.key === 'ArrowLeft' ? (index + tabs.length - 1) % tabs.length
            : event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : null;
          if (next === null) return;
          event.preventDefault();
          setSelected(next);
          buttons.current[next]?.focus();
        }}>{tab}</button>)}
    </div>
    {tabs.map((tab, index) => <div key={tab} role="tabpanel" hidden={selected !== index}
      id={id + '-panel-' + index} aria-labelledby={id + '-tab-' + index} tabIndex={0}>
      {selected === index && (index === 0 ? <Timeline graph={graph} nodes={nodes} /> : index === 1 ?
        (graph.edges.length ? <div className="table-scroll lineage-table" role="region" aria-label="Lineage relationship table" tabIndex={0}>
          <table><thead><tr>{['Source record', 'Derived record', 'Certainty', 'Evidence', 'Recorded', ...(onCorrectSource ? ['Action'] : [])].map(title =>
            <th scope="col" key={title}>{title}</th>)}</tr></thead>
            <tbody>{graph.edges.map(edge => <tr key={edge.id}>
              {[edge.source_id, edge.child_id].map(id => {
                const node = nodes.get(id)!;
                return <td key={id}>
                  <IconLink href={node.kind === 'container' ? recordLink(node) : focusLink(node.id)}
                    label={recordLabel(node)} photo={recordPhoto(node)} caption />
                </td>;
              })}
              <td><span className={'lineage-certainty ' + edge.certainty}>{certaintyLabel(edge)}</span></td>
              <td className="preserve-text">{edge.evidence || 'No evidence note'}{edge.corrected_from && <p className="muted">Corrected from {nodes.get(edge.corrected_from)?.code ?? edge.corrected_from} on {displayDate(edge.corrected_at ?? edge.recorded_at)}. Reason: {edge.correction_reason}</p>}</td>
              <td><time dateTime={edge.recorded_at}>{displayDate(edge.recorded_at)}</time></td>
              {onCorrectSource && <td><button className="secondary" onClick={() => onCorrectSource(edge)}>Correct source</button></td>}
            </tr>)}</tbody>
          </table>
        </div> : <p className="lineage-tab-note">No source relationships recorded.</p>)
        : index === 2 ? <Provenance graph={graph} nodes={nodes} />
        : <dl className="lineage-metrics">
          <div><dt>Records in view</dt><dd>{graph.nodes.length}</dd></div>
          <div><dt>Confirmed links</dt><dd>{graph.edges.filter(edge => edge.certainty === 'confirmed').length}</dd></div>
          <div><dt>Possible links</dt><dd>{graph.edges.filter(edge => edge.certainty === 'possible').length}</dd></div>
          <div><dt>Fruiting containers</dt><dd>{graph.nodes.filter(node => node.kind === 'container').length}</dd></div>
        </dl>)}
    </div>)}
  </div>;
}
