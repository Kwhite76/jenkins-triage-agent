/**
 * Layer: Jenkins. Shared library step that failing jobs call.
 *
 * Jenkins turns this file's name into a step, so a job can write:
 *
 *   post { failure { triageFailure() } }
 */

/**
 * Start a triage of this failed build.
 *
 * It never waits for the triage, and no error in here can change this build's
 * result. It does nothing if TRIAGE_ENABLED is off, if this is the triage job
 * itself, or if the triage job started this build to test a fix.
 *
 * @param args optional settings: triageJob (path of the triage job),
 *             repo ("owner/name") and commit. By default they come from
 *             TRIAGE_JOB_PATH, GIT_URL and GIT_COMMIT.
 */
void call(Map args = [:]) {
    try {
        String enabled = (env.TRIAGE_ENABLED ?: 'true').toString().trim().toLowerCase()
        if (enabled in ['false', '0', 'no', 'off']) {
            echo 'Triage is switched off (TRIAGE_ENABLED).'
            return
        }
        String triageJob = (args.triageJob ?: env.TRIAGE_JOB_PATH ?: 'jenkins-triage').toString()
        while (triageJob.startsWith('/')) {
            triageJob = triageJob.substring(1)
        }
        // A triage must never start another triage.
        if (env.TRIAGE_RUN == 'true' || env.JOB_NAME == triageJob) {
            echo 'This is the triage job, so no triage was started.'
            return
        }
        if (startedBy(triageJob)) {
            echo 'This build tests a fix, so no triage was started.'
            return
        }
        String repo = (args.repo ?: repoFromUrl(env.GIT_URL)).toString()
        String commit = (args.commit ?: env.GIT_COMMIT ?: '').toString()
        build(
            job: '/' + triageJob,
            wait: false,
            propagate: false,
            parameters: [
                string(name: 'FAILED_JOB', value: env.JOB_NAME),
                string(name: 'FAILED_BUILD', value: env.BUILD_NUMBER),
                string(name: 'FAILED_REPO', value: repo),
                string(name: 'FAILED_COMMIT', value: commit)
            ]
        )
    } catch (Exception e) {
        echo "Triage could not be started: ${e}. This build's result is not affected."
    }
}

/**
 * Check if a job started this build.
 *
 * @param job full name of the job
 * @return true if it did, false if not or if Jenkins does not say
 */
private boolean startedBy(String job) {
    try {
        for (cause in currentBuild.getBuildCauses()) {
            if (cause.upstreamProject == job) {
                return true
            }
        }
    } catch (Exception e) {
        echo "The cause of this build can't be read: ${e}"
    }
    return false
}

/**
 * Read the repo name from a Git address. Any login in the address is dropped.
 *
 * @param url an HTTPS or SSH address, or null
 * @return "owner/name", or an empty string if the address is missing or too short
 */
private String repoFromUrl(url) {
    if (!url) {
        return ''
    }
    String path = url.toString().trim()
    if (path.endsWith('.git')) {
        path = path.substring(0, path.length() - 4)
    }
    List parts = path.tokenize('/:')
    return parts.size() >= 3 ? parts[-2] + '/' + parts[-1] : ''
}
