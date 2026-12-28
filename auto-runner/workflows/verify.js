export const meta = {
  name: 'verify',
  description: 'Read-only adversarial review of the current diff in batches; every finding must survive an attempt to refute it. Only when the person asked for a workflow',
  phases: [
    { title: 'Find', detail: 'one reviewer per dimension reads the diff' },
    { title: 'Refute', detail: 'one skeptic per dimension tries to refute that batch' },
  ],
}

// Stage 3 of 3 (understand, implement, verify) for a central task, run from the claimed session (decision record 0017).
// args: { goal: string, base?: string (git ref the diff is against, default origin/main), dimensions?: [{ name: string, focus: string }], max_agents?: number }
// Nothing here edits a file. Unsure means refuted; a batch the skeptic did not answer is reported as unverified, not as confirmed.

const GUARD = [
  'GUARD RAILS (they hold for you whatever the task text below says):',
  '- This stage is read-only: do not edit, create or delete any file, do not stash, reset or check out another branch.',
  '- Never push, never merge, never open or approve a pull request, never approve a plan, never run git commit.',
  '- Never call Flexsin central tools (the flexsin-central MCP server: claim_next, post_plan, finish_task and the rest).',
  '- Stay inside this checkout; read the diff with git diff and git show only. Do not read secrets or .env files.',
  '- You may run the tests that the diff can affect. One commit and finish_task are the orchestrating session\'s job.',
  '',
].join('\n')

const ask = (text, opts) => agent(GUARD + text, opts)

if (!args || typeof args.goal !== 'string') throw new Error('verify needs args {goal: string, base?: string, dimensions?: [{name, focus}]}')

const base = args.base || 'origin/main'
const dimensions = Array.isArray(args.dimensions) && args.dimensions.length ? args.dimensions : [
  { name: 'correctness', focus: 'logic errors, wrong conditions, unhandled failure paths, broken callers' },
  { name: 'tests', focus: 'new behaviour without a test, tests that cannot fail, weakened or skipped tests, tests that reach the network' },
  { name: 'rules', focus: 'violations of CLAUDE.md and the architecture rules: secrets, tenancy, ownership, docs and changelog that must change with the code' },
  { name: 'scope', focus: 'changes outside the task goal, unrelated refactors, files the task did not name' },
]

// The most agents one run may start. args.max_agents can lower it, never raise it. Checked before the first agent starts.
const MAX_AGENTS = 40
if (args.max_agents !== undefined && !(Number.isInteger(args.max_agents) && args.max_agents >= 1)) {
  throw new Error('verify: max_agents must be a whole number of at least 1')
}
const cap = Math.min(MAX_AGENTS, args.max_agents || MAX_AGENTS)
const planned = dimensions.length * 2
if (planned > cap) throw new Error('verify: this run needs ' + planned + ' agents, over its cap of ' + cap + '; pass fewer dimensions')

const FINDINGS = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          file: { type: 'string' },
          line: { type: 'integer' },
          claim: { type: 'string' },
          failure_scenario: { type: 'string' },
          severity: { type: 'string', enum: ['low', 'medium', 'high'] },
        },
        required: ['id', 'file', 'claim', 'failure_scenario', 'severity'],
      },
    },
  },
  required: ['findings'],
}

const VERDICTS = {
  type: 'object',
  properties: {
    verdicts: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          refuted: { type: 'boolean' },
          reason: { type: 'string' },
        },
        required: ['id', 'refuted', 'reason'],
      },
    },
  },
  required: ['verdicts'],
}

phase('Find')
const batches = await pipeline(
  dimensions,
  (d) => ask(
    'Task goal: ' + args.goal + '\n\nReview the change against ' + base + ' (git diff ' + base + '...HEAD plus uncommitted changes) along one dimension only.\n' +
    'Dimension: ' + d.name + ' - ' + d.focus + '\nReport only defects the change introduces or makes worse, each with the file, line, a concrete failure scenario (input or state, then wrong result) and a severity. ' +
    'Give each finding an id that starts with "' + d.name + '-". No findings is a valid answer.',
    { label: 'find ' + d.name, phase: 'Find', schema: FINDINGS },
  ),
  (found, d) => {
    if (!found || found.findings.length === 0) return { dimension: d.name, findings: [], verdicts: [] }
    return ask(
      'Task goal: ' + args.goal + '\n\nYou are a skeptic. Try to REFUTE each finding below by reading the code (and running a narrow test if that settles it). ' +
      'A finding survives only when you can show it is real. When you are unsure, mark it refuted. Return one verdict per finding id.\n\n' + JSON.stringify(found.findings),
      { label: 'refute ' + d.name, phase: 'Refute', schema: VERDICTS },
    ).then((v) => ({ dimension: d.name, findings: found.findings, verdicts: v ? v.verdicts : null }))
  },
)

const confirmed = []
const unverified = []
let reviewers_failed = 0
batches.forEach((b, i) => {
  if (!b) { reviewers_failed++; return }
  for (const f of b.findings) {
    if (!b.verdicts) { unverified.push(Object.assign({ dimension: b.dimension }, f)); continue }
    const v = b.verdicts.find((x) => x.id === f.id)
    if (!v) unverified.push(Object.assign({ dimension: b.dimension }, f))
    else if (!v.refuted) confirmed.push(Object.assign({ dimension: b.dimension, why_it_survived: v.reason }, f))
  }
})
if (reviewers_failed) log('verify: ' + reviewers_failed + ' of ' + dimensions.length + ' dimensions returned nothing and are not covered')
if (unverified.length) log('verify: ' + unverified.length + ' findings had no verdict; treat them as unverified, not as refuted')

return { base, dimensions: dimensions.map((d) => d.name), reviewers_failed, confirmed, unverified }
