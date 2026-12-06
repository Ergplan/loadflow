// "Grid basics" — ten short pages. Plain HTML strings so wording can be edited
// without touching components. Keep each page to about two minutes of reading.
export type LearnPage = { slug: string; title: string; minutes: number; html: string };

export const LEARN: LearnPage[] = [
  {
    slug: "parts", title: "What the grid is made of", minutes: 2, html: `
<p>Think of the grid as a road network for electricity.</p>
<ul>
<li><b>Buses</b> are the junctions: usually substations, where several lines meet.</li>
<li><b>Lines</b> are the roads: overhead lines or cables between two buses.</li>
<li><b>Transformers</b> are the ramps between motorways and local roads. They change the voltage, for example from 220 kV down to 33 kV.</li>
<li><b>Generators</b> put power in: power stations, solar and wind plants, batteries when they discharge.</li>
<li><b>Loads</b> take power out: towns, factories, data centres, batteries when they charge.</li>
</ul>
<p class="key">When you ask "can this plant connect here?", you are asking whether the roads and junctions near that point can carry the extra traffic, in normal times and when one road is closed.</p>`,
  },
  {
    slug: "voltage", title: "Voltage, and why it has limits", minutes: 2, html: `
<p>Voltage is like water pressure in pipes. Every bus has a normal voltage, such as 132 kV or 33 kV.</p>
<p>Engineers write voltage as a fraction of normal, called <b>per unit (pu)</b>. 1.00 pu is exactly normal; 0.95 pu is 95% of normal; 1.05 pu is 105%.</p>
<h3>Why limits matter</h3>
<ul>
<li><b>Too low</b> (below about 95%): motors overheat, equipment trips, and in the worst case voltage collapses.</li>
<li><b>Too high</b> (above about 105%): insulation is stressed and equipment can fail.</li>
</ul>
<p>Grid Studio checks normal running against 95–105%, and emergencies (after an outage) against 90–110%. You can change these in Expert mode.</p>
<p class="key">A big load pulls voltage down near it. A big solar or wind plant usually pushes voltage up, especially at night or at light load.</p>`,
  },
  {
    slug: "power", title: "MW, MVAr and MVA", minutes: 2, html: `
<p>Power comes in two kinds:</p>
<ul>
<li><b>MW (real power)</b> does the work: it turns motors and heats furnaces.</li>
<li><b>MVAr (reactive power)</b> does no work, but it holds the voltage up. Motors and long lines use it; capacitors and many plants can supply it.</li>
</ul>
<p>Together they make <b>MVA</b>, the total that equipment must be rated for. A factory using 20 MW at a power factor of 0.95 also draws about 6.6 MVAr, so it needs about 21 MVA of capacity.</p>
<p class="key">When a check says "voltage runs low", adding reactive power support (MVAr) near that point is often the cheapest fix.</p>`,
  },
  {
    slug: "loadflow", title: "What a load flow does", minutes: 2, html: `
<p>A load flow is a snapshot of the grid at one moment. Give it every generator's output and every load's demand, and it works out:</p>
<ul><li>the voltage at every bus,</li><li>how much power flows in every line and transformer,</li><li>and the losses.</li></ul>
<p>One generator, called the <b>slack</b>, makes up whatever is missing so supply equals demand.</p>
<p>Grid Studio runs two snapshots for every question: <b>normal load</b> (a busy day) and <b>light load</b> (60% of normal, like a quiet night). Low voltage problems show up at normal load; high voltage problems show up at light load.</p>`,
  },
  {
    slug: "heat", title: "Lines and transformers getting too hot", minutes: 2, html: `
<p>Every line and transformer has a <b>rating</b>: the most power it can carry without overheating, in MVA.</p>
<p><b>Loading</b> is how much it carries as a percentage of its rating. Above 100% the conductor sags and ages faster; protection may trip it.</p>
<p>Some network files do not include ratings. Grid Studio then cannot check for overloads and says so. In Expert mode you can set a rating for lines without one.</p>`,
  },
  {
    slug: "n1", title: "N-1: planning for something to break", minutes: 2, html: `
<p>Lines get hit by lightning; transformers fail. Grids are planned so that losing any <b>one</b> element (that is the "1" in N-1) does not cause a problem.</p>
<p>Grid Studio switches off each nearby line, transformer and generator one at a time and solves the load flow again. It compares each outage <b>with and without</b> your new connection, and reports only the outages your connection makes worse.</p>
<ul><li>If an outage cuts a bus off completely, that is <b>islanding</b>: the load there loses supply.</li>
<li>If the new connection hangs off a single line, losing that line simply disconnects it. That is expected and is not counted as a problem.</li></ul>`,
  },
  {
    slug: "faults", title: "Faults and grid strength", minutes: 2, html: `
<p>A <b>fault</b> is a short-circuit, from lightning, a fallen tree or failed insulation. Voltage near it drops almost to zero until protection trips the faulted line, usually within <b>0.1 seconds</b>.</p>
<p>How hard the grid pushes current into a fault shows how <b>strong</b> it is at that point (the short-circuit level). A strong point keeps its voltage steady when things change; a weak point swings.</p>
<p class="key">Solar, wind and battery plants need a reasonably strong grid. A large plant at a weak point can make voltages oscillate, even with no fault at all. That is one reason a connection can fail even when the load flow looks fine.</p>`,
  },
  {
    slug: "stability", title: "Stability: the seconds after a fault", minutes: 2, html: `
<p>Large generators all spin in step (in <b>synchronism</b>). A fault upsets that balance for a moment. The question is whether everything settles back.</p>
<ul>
<li><b>Stable</b>: generators swing a little and settle; voltages recover; frequency returns near 50 Hz.</li>
<li><b>Unstable</b>: a generator slips out of step, or oscillations grow, and protection would trip parts of the grid.</li>
</ul>
<p>Grid Studio simulates a short-circuit at the connection point, cleared in 0.1 s, and watches the next eight seconds. This needs generator models from a <b>.dyr</b> file; without one, the stability check is skipped and the answer says so.</p>`,
  },
  {
    slug: "reading", title: "How to read a Grid Studio answer", minutes: 2, html: `
<p>Every answer starts with a coloured verdict:</p>
<ul>
<li><b class="g">Yes</b>: every check passed.</li>
<li><b class="h">Yes, with conditions</b>: it works, but something needs attention, usually an N-1 case.</li>
<li><b class="r">No, not as specified</b>: at least one limit is broken. Look at "What you could try".</li>
<li><b>Couldn't tell</b>: a check could not run; the notes say why.</li>
</ul>
<p>Below the verdict, each check explains in a sentence what was tested and what happened, with the key numbers. "Show me the details" opens the full tables and charts that an engineer would use.</p>`,
  },
  {
    slug: "limits", title: "What Grid Studio can and cannot tell you", minutes: 2, html: `
<p>Grid Studio is a <b>pre-study</b> tool. It tells you early, and cheaply, whether a connection is likely to work and what to fix.</p>
<h3>It can</h3>
<ul><li>read PSS/E network files (.raw versions 32–35 and .rawx, with .dyr for stability; a .sav must first be saved as RAW in PSS/E),</li><li>run load flow, N-1 and stability checks,</li><li>suggest what to change.</li></ul>
<h3>It cannot</h3>
<ul><li>replace the formal connectivity study for CTU, Grid-India or a state utility, which is still done in PSS/E,</li>
<li>study very fast effects (electromagnetic transients), harmonics or protection settings,</li>
<li>know about equipment that is not in the network file.</li></ul>
<p class="key">Results are only as good as the network file. Always use the latest case from the utility.</p>`,
  },
];
