import { useEffect, useState } from 'react';
import { message, request, type Strain } from './client';
type Item = { event_id: string | number; record_id: string; code: string; name: string; strain_name: string;
  record_type: string; stage: string | null; observed_on: string; confirmed_at: string | null;
  assessment: string | null; outcome: string | null; note: string; event_type: string;
  evidence_photo_id: string | null; discard_reason?: string | null };
type Data = { items: Item[]; totals: Record<string, number>; rate: { numerator: number; denominator: number; value: number | null; cohort: string };
  historical_coverage: string; has_cohort: boolean };
type Recipe = { id: string; name: string; category: string };
const today = new Date();
const iso = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset()*60000).toISOString().slice(0,10);
const first = new Date(today); first.setDate(first.getDate()-29);

export function ContaminationHistory() {
  const [data,setData]=useState<Data|null>(null); const [strains,setStrains]=useState<Strain[]>([]);
  const [recipes,setRecipes]=useState<Recipe[]>([]); const [start,setStart]=useState(iso(first)); const [end,setEnd]=useState(iso(today));
  const [type,setType]=useState(''); const [stage,setStage]=useState(''); const [strain,setStrain]=useState(''); const [recipe,setRecipe]=useState('');
  const [search,setSearch]=useState(''); const [attempt,setAttempt]=useState(0); const [error,setError]=useState('');
  const [assessment,setAssessment]=useState(''); const [outcome,setOutcome]=useState(''); const [drilldown,setDrilldown]=useState('');
  useEffect(()=>{const c=new AbortController();
    void request<{items:Strain[]}>('collection','GET',undefined,c.signal).then(v=>setStrains(v.items)).catch(()=>{});
    void request<{items:Recipe[]}>('recipes','GET',undefined,c.signal).then(v=>setRecipes(v.items)).catch(()=>{});
    return()=>c.abort();},[]);
  useEffect(()=>{const c=new AbortController();const params=new URLSearchParams({start_on:start,end_on:end});
    if(type)params.set('record_type',type);if(stage)params.set('stage',stage);if(strain)params.set('strain_id',strain);
    if(recipe)params.set('recipe_id',recipe);if(search.trim())params.set('search',search.trim());
    void request<Data>('contamination-history?'+params,'GET',undefined,c.signal).then(v=>{if(!c.signal.aborted){setData(v);setError('');}})
      .catch(e=>{if(!c.signal.aborted)setError(message(e));});return()=>c.abort();},[start,end,type,stage,strain,recipe,search,attempt]);
  return <section className="panel contamination-history">
    {error&&<p className="notice error" role="alert">{error}<button className="secondary" onClick={()=>setAttempt(v=>v+1)}>Reload</button></p>}
    <form className="history-filters" onSubmit={e=>e.preventDefault()}>
      <label>From<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label>
      <label>Through<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label>
      <label>Record type<select value={type} onChange={e=>setType(e.target.value)}><option value="">All types</option>
        {['agar','liquid','spawn','slant','container'].map(v=><option key={v} value={v}>{v==='liquid'?'Liquid culture':v==='container'?'Fruiting container':v}</option>)}</select></label>
      <label>Stage at detection<input value={stage} onChange={e=>setStage(e.target.value)} placeholder="Any stage"/></label>
      <label>Strain<select value={strain} onChange={e=>setStrain(e.target.value)}><option value="">All strains</option>
        {strains.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
      <label>Recipe<select value={recipe} onChange={e=>setRecipe(e.target.value)}><option value="">All recipes</option>
        {recipes.map(v=><option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
      <label className="history-search">Search<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Code, record, or strain"/></label>
      <label>Assessment<select value={assessment} onChange={e=>setAssessment(e.target.value)}><option value="">All assessments</option><option value="suspected">Suspected</option><option value="confirmed">Confirmed</option></select></label>
      <label>Resolution<select value={outcome} onChange={e=>setOutcome(e.target.value)}><option value="">All outcomes</option><option value="still_monitoring">Still monitoring</option><option value="cleared_after_review">Cleared after review</option><option value="discarded">Discarded</option></select></label>
    </form>
    {data&&<>
      <dl className="contamination-totals">
        <div><dt><button className="text-link" onClick={()=>setDrilldown('confirmed')}>Confirmed incidents</button></dt><dd>{data.totals.confirmed_incidents}</dd></div>
        <div><dt><button className="text-link" onClick={()=>setDrilldown('affected')}>Unique affected records</button></dt><dd>{data.totals.unique_affected_records}</dd></div>
        <div><dt><button className="text-link" onClick={()=>setDrilldown('lc')}>Failed LC test attempts</button></dt><dd>{data.totals.failed_lc_test_attempts}</dd></div>
        <div><dt><button className="text-link" onClick={()=>setDrilldown('discard')}>Contamination discards</button></dt><dd>{data.totals.contamination_discards}</dd></div>
      </dl>
      {(assessment||outcome||drilldown)&&<p className="panel-copy"><button className="secondary" onClick={()=>{setAssessment('');setOutcome('');setDrilldown('')}}>Clear History filters</button></p>}
      <section className="contamination-rate"><h2>Confirmed incident rate</h2>
        {data.has_cohort?<p>{data.rate.numerator} confirmed records / {data.rate.denominator} eligible records
          {' · '}{(100*(data.rate.value??0)).toFixed(1)}%</p>:<p>No eligible records in this period.</p>}
        <p className="muted">{data.rate.cohort}</p><p className="muted">{data.historical_coverage}</p>
      </section>
      <div className="table-scroll"><table><thead><tr><th>Observed / date</th><th>Record</th><th>Type · stage</th><th>Assessment / reason</th><th>Outcome</th></tr></thead>
        <tbody>{data.items.filter(item=>!assessment||item.assessment===assessment)
          .filter(item=>!outcome||item.outcome===outcome)
          .filter(item=>!drilldown || (drilldown==='confirmed'&&(item.event_type==='incident'&&item.assessment==='confirmed'))
            || (drilldown==='affected'&&(item.event_type==='incident'&&item.assessment==='confirmed'))
            || (drilldown==='lc'&&item.event_type==='lc_test_failure')
            || (drilldown==='discard'&&item.event_type==='discard'&&item.discard_reason==='contaminated'))
          .map((item,index)=>{
          const href=item.record_type==='container'?'#/grows?container='+item.record_id:'#/cultures?record='+item.record_id;
          const assessment=item.event_type==='discard'?(item.discard_reason==='contaminated'?'Contaminated discard':item.discard_reason==='accidental_damage'?'Accidental damage':item.discard_reason==='other'?'Other discard':item.discard_reason==='used_for_transfer'?'Used for transfer':'Reason unknown'):(item.assessment||'Unknown');
          return <tr key={String(item.event_id)+'-'+index}><td>{item.observed_on}</td><td><a href={href}>{item.code} · {item.name}</a><small>{item.strain_name}</small>
            {item.evidence_photo_id&&<a href={'/api/v1/culture-photos/'+item.evidence_photo_id} target="_blank" rel="noreferrer"><img className="history-evidence" src={'/api/v1/culture-photos/'+item.evidence_photo_id+'?thumbnail=true'} alt={'Evidence photo for '+item.code}/></a>}</td>
            <td>{item.record_type}{item.stage?' · '+item.stage:''}</td><td>{item.event_type==='lc_test_failure'?'Failed test attempt · '+item.note:assessment}{item.confirmed_at?' · confirmed '+new Date(item.confirmed_at).toLocaleDateString():''}</td>
            <td>{item.event_type==='incident'?item.outcome:'Discarded'}</td></tr>})}</tbody>
      </table>{!data.items.length&&<p className="panel-copy">No incident or discard history in this period.</p>}</div>
    </>}
  </section>;
}
