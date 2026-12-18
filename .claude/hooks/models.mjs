/**
 * PreToolUse hook for your own Claude Code sessions: Opus plans and Sonnet builds.
 *
 * Claude Code says which model is asking. Files that plan a change can only be
 * written by Opus, and every other file in this repo only by Sonnet. The
 * triage agents never reach this, because they have no tool that writes.
 *
 * It is JavaScript because OpenSpec needs Node.js anyway, and Python is often
 * missing on Windows. Shell commands that write files are not covered.
 */
import { readFileSync } from 'node:fs';
import { isAbsolute, relative, resolve } from 'node:path';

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
    if (String(call.model).toLowerCase().includes(needed)) return null;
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
