/**
 * What makes an OpenSpec plan complete. One definition, used in three places: the
 * Claude Code hook (models.mjs), the check on commits (.github/scripts/check-plan.mjs),
 * and through that check, the Git hook and GitHub.
 *
 * It works on a list of paths and a function that reads one, so that the hook can use
 * the folder and the commit check can use Git. Paths have forward slashes, also on Windows.
 */

/** Where unfinished changes live, and where finished ones are kept in a folder named archive. */
export const CHANGES = 'openspec/changes/';

/** A line of .openspec.yaml that says the change needs no spec. */
const SKIP = /^skip_specs:\s*true\s*(#.*)?$/m;

/**
 * Split the path of a file inside a change folder.
 *
 * @param {string} path path inside the repo, with forward slashes
 * @returns {{archived: boolean, name: string, rest: string}|null} which change it belongs to and where
 *     in it, or null if it is not inside a change folder
 */
export function splitChange(path) {
    if (!path.startsWith(CHANGES)) return null;
    const parts = path.slice(CHANGES.length).split('/');
    const archived = parts[0] === 'archive';
    if (archived) parts.shift();
    if (parts.length < 2 || !parts[0]) return null;
    return { archived, name: parts[0], rest: parts.slice(1).join('/') };
}

/**
 * List what a change folder still lacks. Nothing is lacking if the plan is complete.
 *
 * @param {string[]} files paths inside the change folder, with forward slashes
 * @param {Function} read gives the text of one of those files
 * @returns {string[]} what is missing, in plain words
 */
export function lacking(files, read) {
    const missing = [];
    if (!files.includes('proposal.md')) missing.push('proposal.md');
    if (!files.includes('tasks.md')) missing.push('tasks.md');
    else if (!/^\s*[-*] \[[ xX]\] \S/m.test(read('tasks.md'))) missing.push('a task in tasks.md');
    const skips = files.includes('.openspec.yaml') && SKIP.test(read('.openspec.yaml'));
    const specs = files.some((file) => /^specs\/.+\/spec\.md$/.test(file));
    if (!skips && !specs) missing.push('a spec.md below specs/');
    return missing;
}

/**
 * Review every unfinished change in a list of paths.
 *
 * @param {string[]} paths every path inside the repo that may belong to a change
 * @param {Function} read gives the text of one of those paths
 * @returns {Map<string, string[]>} for each change name, what it lacks. An empty list means complete
 */
export function review(paths, read) {
    const folders = new Map();
    for (const path of paths) {
        const found = splitChange(path);
        if (!found || found.archived) continue;
        if (!folders.has(found.name)) folders.set(found.name, []);
        folders.get(found.name).push(found.rest);
    }
    const result = new Map();
    for (const [name, files] of folders) {
        result.set(name, lacking(files, (file) => read(`${CHANGES}${name}/${file}`)));
    }
    return result;
}
