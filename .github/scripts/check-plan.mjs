/**
 * Check that a set of commits comes with an OpenSpec plan.
 *
 * Usage: node check-plan.mjs <start> <end>
 *
 * It judges what is in Git at the end commit, not what lies in the working folder. The same
 * script runs in the Git hook before a push, and on GitHub after one. Exit code 0 means the
 * commits are fine and 1 means they are refused, with a short message. Any error refuses too.
 *
 * It uses Git through execFileSync with an argument list, never through a shell, and reads
 * file names with -z, so a strange file name can't change what runs.
 */
import { execFileSync } from 'node:child_process';
import { CHANGES, lacking, splitChange } from '../../.claude/hooks/plans.mjs';

/** The address of the bot that saves new scores, see .github/workflows/scores.yml. */
const BOT = '41898282+github-actions[bot]@users.noreply.github.com';

/** The only files that the bot's commit may change without a plan. */
const SCORES = new Set(['evals/latest.json', 'README.md']);

/** What to type to start a plan, for every message that refuses. */
const HELP = 'Plan it first: ask Claude Code for /openspec-propose, then build it with /openspec-apply-change.';

/**
 * Run Git and give back what it printed.
 *
 * @param {string[]} args the arguments, one by one
 * @returns {string} the output
 */
function git(args) {
    return execFileSync('git', args, {
        encoding: 'utf8',
        maxBuffer: 256 * 1024 * 1024,
        stdio: ['ignore', 'pipe', 'pipe'],
    });
}

/**
 * Split Git's output, which -z ends each name with a zero byte.
 *
 * @param {string[]} args the arguments of a Git command that prints with -z
 * @returns {string[]} the names
 */
function names(args) {
    return git(args).split('\0').filter(Boolean);
}

/**
 * Find the commit that a name stands for.
 *
 * @param {string} name a commit or something that points at one
 * @returns {string|null} the full hash, or null if there is no such commit
 */
function commitOf(name) {
    // A name that starts with a dash would be read as an option.
    if (!name || name.startsWith('-')) return null;
    try {
        return git(['rev-parse', '--verify', '--quiet', `${name}^{commit}`]).trim();
    } catch {
        return null;
    }
}

/**
 * Work out where the commits begin.
 *
 * @param {string} given the start that the caller gave, which may be empty, all zeros or unknown
 * @param {string} end the last commit
 * @returns {string} the commit before the first one that counts
 */
function startOf(given, end) {
    const known = /^0+$/.test(given) ? null : commitOf(given);
    if (known) return known;
    const base = commitOf('origin/main') && git(['merge-base', 'origin/main', end]).trim();
    if (!base) throw new Error('The start of the push is unknown, and there is no origin/main to compare with.');
    if (base !== end) return base;
    // The end is on main itself, so only its own commit is new.
    const parent = commitOf(`${end}^`);
    if (!parent) throw new Error('The start of the push is unknown, and the end has no commit before it.');
    return parent;
}

/**
 * Group the files under the changes folder at a commit by the change they belong to.
 *
 * @param {string} commit the commit
 * @returns {Map<string, {archived: boolean, name: string, files: string[]}>} each change, by a key
 */
function plansAt(commit) {
    const plans = new Map();
    for (const path of names(['ls-tree', '-r', '-z', '--name-only', commit, '--', CHANGES.replace(/\/$/, '')])) {
        const found = splitChange(path);
        if (!found) continue;
        const key = `${found.archived}/${found.name}`;
        if (!plans.has(key)) plans.set(key, { archived: found.archived, name: found.name, files: [] });
        plans.get(key).files.push(found.rest);
    }
    return plans;
}

/**
 * Collect the files that the commits changed, leaving out the bot's score commits.
 *
 * @param {string} start the commit before the first one
 * @param {string} end the last commit
 * @returns {Set<string>} the paths
 */
function changedFiles(start, end) {
    const changed = new Set();
    // Merge commits only bring in what the other commits in the range already have.
    for (const commit of git(['rev-list', '--no-merges', `${start}..${end}`]).split('\n').filter(Boolean)) {
        const files = names(['diff-tree', '--root', '--no-commit-id', '--no-renames', '-r', '-z', '--name-only', commit]);
        const author = git(['log', '-1', '--format=%ae', commit]).trim();
        if (author === BOT && files.length && files.every((file) => SCORES.has(file))) continue;
        files.forEach((file) => changed.add(file));
    }
    return changed;
}

/**
 * Decide if any plan belongs to the commits.
 *
 * @param {Set<string>} changed the paths that the commits changed
 * @param {string} start the commit before the first one
 * @param {string} end the last commit
 * @returns {{found: boolean, problems: string[]}} if a complete plan was touched, and what the others lack
 */
function findPlan(changed, start, end) {
    const before = plansAt(start);
    const after = plansAt(end);
    const touched = new Set([...changed].map(splitChange).filter(Boolean).map((p) => `${p.archived}/${p.name}`));
    const problems = [];
    for (const key of touched) {
        const plan = after.get(key);
        // A change that is gone, or was archived before these commits, belongs to some other change.
        if (!plan || (plan.archived && before.has(key))) continue;
        const folder = `${CHANGES}${plan.archived ? 'archive/' : ''}${plan.name}`;
        const missing = lacking(plan.files, (file) => git(['cat-file', 'blob', `${end}:${folder}/${file}`]));
        if (!missing.length) return { found: true, problems };
        problems.push(`${folder} lacks ${missing.join(', ')}.`);
    }
    return { found: false, problems };
}

/**
 * Check one set of commits.
 *
 * @param {string} given the start that the caller gave
 * @param {string} last the end that the caller gave
 * @returns {{ok: boolean, message: string}} the verdict, and a short message for people
 */
function check(given, last) {
    const end = commitOf(last);
    if (!end) throw new Error(`The end of the push, ${JSON.stringify(last)}, is not a commit.`);
    const start = startOf(given, end);
    const changed = changedFiles(start, end);
    const outside = [...changed].filter((path) => !path.startsWith('openspec/'));
    if (!outside.length) return { ok: true, message: 'No file outside openspec/ changes, so no plan is needed.' };
    const { found, problems } = findPlan(changed, start, end);
    if (found) return { ok: true, message: 'The change comes with a complete OpenSpec plan.' };
    const shown = outside.slice(0, 20).map((path) => `  ${JSON.stringify(path)}`);
    if (outside.length > shown.length) shown.push(`  and ${outside.length - shown.length} more`);
    const why = problems.length ? problems.join(' ') : 'These commits add or update no OpenSpec change.';
    return { ok: false, message: `Refused: files changed without a plan.\n${shown.join('\n')}\n${why} ${HELP}` };
}

try {
    const [start = '', end = ''] = process.argv.slice(2);
    const verdict = check(start, end);
    console.log(verdict.message);
    process.exit(verdict.ok ? 0 : 1);
} catch (error) {
    // A check that breaks must not let anything through.
    console.error(`Refused: the plan check failed (${error.message})`);
    process.exit(1);
}
