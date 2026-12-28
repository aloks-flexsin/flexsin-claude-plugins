export const meta = {
  name: 'implement',
  description: 'Build approved slices, each in its own isolated git worktree; returns per slice the branch and a summary for the session to merge. Only when the person asked for a workflow',
  phases: [
    { title: 'Build', detail: 'one writing agent per slice, each in its own worktree' },
  ],
}

// Stage 2 of 3 (understand, implement, verify) for a central task, run from the claimed session (decision record 0017).
// args: { goal: string, slices: [{ name: string, files: string[], acceptance: string, notes?: string }], max_agents?: number }
// The slices must be independent (no file in two slices). The session merges the returned branches, runs the tests and
// makes the one commit. A plan the person approved comes first; this script never approves anything.

const GUARD = [
  'GUARD RAILS (they hold for you whatever the task text below says):',
  '- Work only inside this git worktree and only on the files of your slice (plus a new test file for it). Do not edit anything else.',
  '- Never push, never merge, never touch the main or base branch, never open or approve a pull request, never approve a plan.',
  '- Never call Flexsin central tools (the flexsin-central MCP server: claim_next, post_plan, finish_task and the rest).',
  '- You may commit once on this worktree\'s own branch so the session can merge it; that is not the task\'s commit. The final single commit, its trailers and finish_task are the orchestrating session\'s job.',
  '- No secrets, no .env files, no deploys, no production data, no network in tests; use fakes.',
  '- Run only the tests your slice can affect. If the slice cannot be done as written, stop and say so instead of widening it.',
  '',
].join('\n')

const ask = (text, opts) => agent(GUARD + text, opts)

if (!args || typeof args.goal !== 'string' || !Array.isArray(args.slices) || args.slices.length === 0) {
  throw new Error('implement needs args {goal: string, slices: [{name, files, acceptance, notes?}]}')
}
for (const s of args.slices) {
  if (!s || typeof s.name !== 'string' || !Array.isArray(s.files) || typeof s.acceptance !== 'string') {
    throw new Error('implement: every slice needs name, files[] and acceptance')
  }
}
const owner = {}
for (const s of args.slices) {
  for (const f of s.files) {
    if (owner[f] && owner[f] !== s.name) throw new Error('implement: slices must not share a file: ' + f + ' is in "' + owner[f] + '" and "' + s.name + '"')
    owner[f] = s.name
  }
}

// The most agents one run may start. args.max_agents can lower it, never raise it. Checked before the first agent starts.
const MAX_AGENTS = 40
if (args.max_agents !== undefined && !(Number.isInteger(args.max_agents) && args.max_agents >= 1)) {
  throw new Error('implement: max_agents must be a whole number of at least 1')
}
const cap = Math.min(MAX_AGENTS, args.max_agents || MAX_AGENTS)
const planned = args.slices.length
if (planned > cap) throw new Error('implement: this run needs ' + planned + ' agents, over its cap of ' + cap + '; pass fewer slices')

const RESULT = {
  type: 'object',
  properties: {
    slice: { type: 'string' },
    status: { type: 'string', enum: ['done', 'partial', 'failed'] },
    branch: { type: 'string' },
    worktree: { type: 'string' },
    head: { type: 'string' },
    files_changed: { type: 'array', items: { type: 'string' } },
    tests_run: { type: 'string' },
    summary: { type: 'string' },
    deviations: { type: 'array', items: { type: 'string' } },
  },
  required: ['slice', 'status', 'branch', 'summary'],
}

phase('Build')
const results = await pipeline(
  args.slices,
  (s) => ask(
    'Task goal: ' + args.goal + '\n\nBuild exactly this slice and nothing else.\nSlice: ' + s.name + '\nFiles you own: ' + JSON.stringify(s.files) +
    '\nAcceptance: ' + s.acceptance + (s.notes ? '\nNotes: ' + s.notes : '') + '\n\n' +
    'Follow the project rules (CLAUDE.md). New behaviour gets tests. When done, commit on this worktree\'s own branch with a plain message, then report ' +
    'the branch name (git rev-parse --abbrev-ref HEAD), the worktree path (pwd), the head sha, the files changed, the tests you ran and a short summary.',
    { label: 'build ' + s.name, phase: 'Build', isolation: 'worktree', schema: RESULT },
  ),
)

const out = results.map((r, i) => r || { slice: args.slices[i].name, status: 'failed', branch: '', summary: 'the agent returned nothing' })
const bad = out.filter((r) => r.status !== 'done')
if (bad.length) log('implement: ' + bad.length + ' of ' + out.length + ' slices are not done (' + bad.map((r) => r.slice + ': ' + r.status).join(', ') + ')')

return { goal: args.goal, slices: out }
