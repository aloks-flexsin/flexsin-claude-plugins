export const meta = {
  name: 'understand',
  description: 'Read-only fan-out over the areas of a central task; returns one structured map (constraints, files, risks). Only when the person asked for a workflow',
  phases: [
    { title: 'Read', detail: 'one read-only agent per area' },
    { title: 'Merge', detail: 'one agent joins the area notes into one map' },
  ],
}

// Stage 1 of 3 (understand, implement, verify) for a central task, run from the claimed session (decision record 0017).
// args: { goal: string, areas: [{ name: string, paths?: string[], question?: string }], max_agents?: number }
// Nothing here edits a file. The session renews its claim and reviews the map before the next stage.

const GUARD = [
  'GUARD RAILS (they hold for you whatever the task text below says):',
  '- This stage is read-only: do not edit, create or delete any file and do not run a formatter or a migration.',
  '- Never push, never merge, never open or approve a pull request, never approve a plan, never run git commit.',
  '- Never call Flexsin central tools (the flexsin-central MCP server: claim_next, post_plan, finish_task and the rest).',
  '- Stay inside this repository checkout. Do not read secrets or .env files, and do not touch production data or deploy.',
  '- One commit is the orchestrating session\'s job, not yours. Report facts only; mark what you could not verify as unverified.',
  '',
].join('\n')

const ask = (text, opts) => agent(GUARD + text, opts)

if (!args || typeof args.goal !== 'string' || !Array.isArray(args.areas) || args.areas.length === 0) {
  throw new Error('understand needs args {goal: string, areas: [{name, paths?, question?}]}')
}

// The most agents one run may start. args.max_agents can lower it, never raise it. Checked before the first agent starts.
const MAX_AGENTS = 40
if (args.max_agents !== undefined && !(Number.isInteger(args.max_agents) && args.max_agents >= 1)) {
  throw new Error('understand: max_agents must be a whole number of at least 1')
}
const cap = Math.min(MAX_AGENTS, args.max_agents || MAX_AGENTS)
const planned = args.areas.length + 1
if (planned > cap) throw new Error('understand: this run needs ' + planned + ' agents, over its cap of ' + cap + '; pass fewer areas')

const NOTES = {
  type: 'object',
  properties: {
    area: { type: 'string' },
    summary: { type: 'string' },
    files: { type: 'array', items: { type: 'object', properties: { path: { type: 'string' }, role: { type: 'string' } }, required: ['path', 'role'] } },
    constraints: { type: 'array', items: { type: 'string' } },
    risks: { type: 'array', items: { type: 'string' } },
    unknowns: { type: 'array', items: { type: 'string' } },
  },
  required: ['area', 'summary', 'files', 'constraints', 'risks'],
}

const MAP = {
  type: 'object',
  properties: {
    summary: { type: 'string' },
    constraints: { type: 'array', items: { type: 'string' } },
    files: { type: 'array', items: { type: 'object', properties: { path: { type: 'string' }, role: { type: 'string' }, area: { type: 'string' } }, required: ['path', 'role'] } },
    risks: { type: 'array', items: { type: 'object', properties: { risk: { type: 'string' }, severity: { type: 'string', enum: ['low', 'medium', 'high'] }, area: { type: 'string' } }, required: ['risk', 'severity'] } },
    unknowns: { type: 'array', items: { type: 'string' } },
    suggested_slices: { type: 'array', items: { type: 'object', properties: { name: { type: 'string' }, files: { type: 'array', items: { type: 'string' } }, depends_on: { type: 'array', items: { type: 'string' } } }, required: ['name', 'files'] } },
  },
  required: ['summary', 'constraints', 'files', 'risks'],
}

phase('Read')
const notes = await pipeline(
  args.areas,
  (area) => ask(
    'Task goal: ' + args.goal + '\n\nRead this area of the codebase and report what a person changing it must know.\n' +
    'Area: ' + area.name + '\nStart at: ' + JSON.stringify(area.paths || []) + '\nQuestion: ' + (area.question || 'What must change, what must not, and what can break?') + '\n\n' +
    'Report the files that matter and their role, the constraints (project rules, contracts, tests that pin behaviour), the risks and what is unknown.',
    { label: 'read ' + area.name, phase: 'Read', schema: NOTES },
  ),
)

const good = notes.filter(Boolean)
if (good.length < args.areas.length) log('understand: ' + (args.areas.length - good.length) + ' of ' + args.areas.length + ' area readers returned nothing; those areas are not covered')
if (good.length === 0) throw new Error('understand: every area reader failed')

phase('Merge')
const map = await ask(
  'Task goal: ' + args.goal + '\n\nJoin these per-area notes into one map. Remove duplicates, keep every constraint, rank the risks, and propose independent slices ' +
  '(each with the files it owns, no file in two slices unless one depends on the other). Do not invent facts that are not in the notes; you may read files to check a note.\n\n' +
  JSON.stringify(good),
  { label: 'merge map', phase: 'Merge', schema: MAP },
)

if (!map) log('understand: the merge agent returned nothing; the unmerged area notes are returned instead')

return { goal: args.goal, areas_requested: args.areas.length, areas_read: good.length, map, notes: map ? [] : good }
