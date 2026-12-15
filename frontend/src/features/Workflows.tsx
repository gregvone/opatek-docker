import { useState } from 'react';
import { recordActions } from './recordActions';
import { IconLink } from '../IconLink';

const actions = Object.values(recordActions);
const tools = [
  ['Receive Material', '#/cultures?create=receive', 'receive'],
  ['Material Records', '#/cultures', 'records'],
  ['Recipes', '#/recipes', 'recipe-book'],
  ['Inventory', '#/inventory', 'inventory'],
] as const;

export function Workflows() {
  const [selected, setSelected] = useState<(typeof actions)[number]>(recordActions.agar);

  return <div className="lab-workflows">
    <nav className="workflow-toolbar" aria-label="Lab workflow tools">
      {tools.map(([label, href, photo]) =>
        <IconLink key={href} href={href} className="workflow-link" label={label} photo={photo} />)}
    </nav>

    <section aria-labelledby="workflow-catalog-title">
      <div className="workflow-catalog-heading">
        <h2 id="workflow-catalog-title">Record Workflows</h2>
        <p>Choose the record you want to create.</p>
      </div>
      <div className="workflow-cards">
        {actions.map(action => <button key={action.art} type="button" className="workflow-card"
          aria-pressed={action === selected} aria-controls="workflow-details" onClick={() => setSelected(action)}>
          <span className={'lab-photo workflow-card-photo ' + action.art} aria-hidden="true"/>
          <span className="workflow-card-copy">
            <strong>{action.title}</strong>
            <span>{action.summary}</span>
          </span>
        </button>)}
      </div>
    </section>

    <div id="workflow-details" className="workflow-details">
      <section className="panel workflow-guide" aria-labelledby="workflow-guide-title">
        <div className="panel-heading"><h2 id="workflow-guide-title">{selected.title} Registration</h2></div>
        <div className="workflow-guide-body">
          <div className={'lab-photo workflow-guide-photo ' + selected.art} aria-hidden="true"/>
          <ol className="workflow-steps">
            <li><strong>Choose a source</strong><p>{selected.source}</p></li>
            <li><strong>Review details</strong><p>{selected.review}</p></li>
            <li><strong>Save and open records</strong><p>{selected.result}</p></li>
          </ol>
        </div>
      </section>
      <aside className="panel workflow-inspector" aria-labelledby="workflow-inspector-title">
        <div className="panel-heading"><h2 id="workflow-inspector-title">Related Records</h2></div>
        <div className="workflow-inspector-body">
          <IconLink href={selected.workspace} className="workflow-link" label={'Open ' + selected.title} photo={selected.art} />
          <IconLink href="#/lineage" className="workflow-link" label="Lineage & Provenance" photo="lineage" />
          <IconLink href={selected.href} className="workflow-link workflow-primary" label={selected.label} photo={selected.art} />
        </div>
      </aside>
    </div>
  </div>;
}
