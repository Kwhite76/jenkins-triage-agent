/**
 * Start a triage of this failed build. Call it from post { failure }:
 *
 *   post { failure { triageFailure() } }
 *
 * It never waits for the triage, and no error in here can change this build's
 * result. Optional arguments: triageJob, repo ("owner/name") and commit.
 */
def call(Map args = [:]) {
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

/** "owner/name" from an HTTPS or SSH address. Any login in the address is dropped. */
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
