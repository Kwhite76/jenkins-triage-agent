/**
 * PreToolUse hook for your own Claude Code sessions: Opus plans and Sonnet builds.
 *
 * Claude Code says which model is asking. Files that plan a change can only be
 * written by Opus, and every other file in this repo only by Sonnet. Sonnet also
 * needs a complete, unfinished OpenSpec change before it writes a file outside
 * openspec/, so nothing is built before it is planned. The triage agents never
 * reach this, because they have no tool that writes.
 *
 * It is JavaScript because OpenSpec needs Node.js anyway, and Python is often
 * missing on Windows. Shell commands that write files are not covered.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { isAbsolute, join, relative, resolve } from 'node:path';
import { CHANGES, review } from './plans.mjs';

/** What to type to get each model. */
const COMMANDS = {
    opus: '/openspec-propose or /openspec-update-change',
    sonnet: '/openspec-apply-change',
};

/**
 * Check if an edit only ticks tasks off, which is part of building.
 *
 * @param {object} input the tool's arguments
 * @returns {boolean} true if nothing else changes
 */
function onlyTicks(input) {
    const unticked = (text) => String(text).replace(/\[[xX ]\]/g, '[ ]');
    return 'old_string' in input && unticked(input.old_string) === unticked(input.new_string);
}

/**
 * Decide which model may write a file.
 *
 * @param {string} path path inside the repo, with forward slashes
 * @param {object} input the tool's arguments
 * @returns {string|null} opus, sonnet, or null if either may
 */
function modelFor(path, input) {
    const plan = /^openspec\/changes\/(?!archive\/)/i.test(path);
    if (plan && /\/tasks\.md$/i.test(path) && onlyTicks(input)) return null;
    return plan ? 'opus' : 'sonnet';
}

/**
 * List every file of the unfinished changes, as paths inside the repo. Links are not followed.
 *
 * @param {string} root the repo's folder
 * @param {string} folder a folder inside the repo, with a slash at the end
 * @returns {string[]} the files, with forward slashes
 */
function listFiles(root, folder) {
    let entries;
    try {
        entries = readdirSync(join(root, folder), { withFileTypes: true });
    } catch (error) {
        // No folder means no change. Any other problem must block.
        if (error.code === 'ENOENT') return [];
        throw error;
    }
    const found = [];
    for (const entry of entries) {
        const path = `${folder}${entry.name}`;
        if (entry.isDirectory() && path !== `${CHANGES}archive`) found.push(...listFiles(root, `${path}/`));
        else if (entry.isFile()) found.push(path);
    }
    return found;
}

/**
 * Say why Sonnet may not build yet.
 *
 * @param {string} root the repo's folder
 * @returns {string|null} the reason, or null if a complete, unfinished change exists
 */
function unplanned(root) {
    const changes = review(listFiles(root, CHANGES), (path) => readFileSync(join(root, path), 'utf8'));
    if ([...changes.values()].some((missing) => missing.length === 0)) return null;
    const lacks = [...changes].map(([name, missing]) => `${name} lacks ${missing.join(', ')}`);
    return lacks.length ? `The plan is not complete: ${lacks.join('; ')}.` : 'There is no OpenSpec change.';
}

/**
 * Judge one call.
 *
 * @param {object} call the PreToolUse event
 * @param {string} root the repo's folder
 * @returns {{decision: string, reason: string}|null} what to tell Claude Code, or null to stay out of it
 */
function judge(call, root) {
    const input = call.tool_input;
    const file = input.file_path ?? input.notebook_path;
    const path = relative(root, resolve(root, file)).replaceAll('\\', '/');
    // Files outside the repo, such as Claude's own notes, are none of our business.
    if (path.startsWith('../') || isAbsolute(path)) return null;
    const needed = modelFor(path, input);
    if (!needed) return null;
    if (!call.model) {
        return { decision: 'ask', reason: `Claude Code did not say which model this is. Only ${needed} should write ${path}.` };
    }
    if (String(call.model).toLowerCase().includes(needed)) {
        // Only building needs a plan. Plans, the main specs and the archive are where the plan lives.
        if (needed !== 'sonnet' || path.startsWith('openspec/')) return null;
        const missing = unplanned(root);
        if (!missing) return null;
        const reason = `${missing} Nothing is built before it is planned, so change nothing. Ask the user to type /openspec-propose to write the plan first.`;
        return { decision: 'deny', reason };
    }
    const reason = `Only ${needed} may write ${path}, and this is ${call.model}. Change nothing. Ask the user to type ${COMMANDS[needed]}, which picks the right model.`;
    return { decision: 'deny', reason };
}

try {
    const verdict = judge(JSON.parse(readFileSync(0, 'utf8')), process.env.CLAUDE_PROJECT_DIR ?? process.cwd());
    if (verdict) {
        const answer = {
            hookEventName: 'PreToolUse',
            permissionDecision: verdict.decision,
            permissionDecisionReason: verdict.reason,
        };
        console.log(JSON.stringify({ hookSpecificOutput: answer }));
    }
} catch (error) {
    // Exit code 2 blocks the call. A check that fails must not let anything through.
    console.error(`Blocked: the model check failed (${error.name})`);
    process.exit(2);
}
