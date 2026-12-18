/**
 * Layer: Jenkins. The triage job, started by vars/triageFailure.groovy.
 *
 * It prepares the node, runs the agent and sends the result. In repos with
 * auto-fix it also opens a pull request, has it tested and reviewed, and merges
 * it. Each step gets only its own credentials, so a step with an agent can never
 * write to GitHub. The number of executors on the triage node caps how many run at once.
 *
 * Parameters:
 *   FAILED_JOB, FAILED_BUILD    which build to triage
 *   FAILED_REPO, FAILED_COMMIT  its GitHub repo and commit, may be empty
 *   DRY_RUN                     write the messages to out/payloads, send nothing, open no PR
 *
 * Global variables:
 *   GITHUB_MCP_IMAGE    required, GitHub's MCP server image, pinned by digest
 *   TRIAGE_ENABLED      false stops all triage
 *   AUTOFIX_ENABLED     false stops only auto-fix
 *   TRIAGE_AGENT_LABEL  node label, default triage
 *   TRIAGE_CLAUDE_AUTH  ANTHROPIC_API_KEY (default) or CLAUDE_CODE_OAUTH_TOKEN
 *   TRIAGE_TARGETS      only to use fewer platforms, such as slack-ci,discord-ci
 *   TRIAGE_STATE_DIR    folder for the dedupe file, default ~/.jenkins-triage
 *   GITHUB_HOST         only for GitHub Enterprise Server
 */
pipeline {
    agent { label "${env.TRIAGE_AGENT_LABEL ?: 'triage'}" }

    options {
        timeout(time: 50, unit: 'MINUTES')
        buildDiscarder(logRotator(daysToKeepStr: '30', numToKeepStr: '500'))
    }

    parameters {
        string(name: 'FAILED_JOB', description: 'Full name of the failed job')
        string(name: 'FAILED_BUILD', description: 'Build number')
        string(name: 'FAILED_REPO', description: 'owner/name, may be empty')
        string(name: 'FAILED_COMMIT', description: 'Commit, may be empty')
        booleanParam(name: 'DRY_RUN', defaultValue: false, description: 'Write the messages to files, send nothing, open no PR')
    }

    environment {
        TRIAGE_RUN = 'true'
        PYTHONUNBUFFERED = '1'
    }

    stages {
        /** Refuse to run on the controller, then install the one Python package. */
        stage('Prepare') {
            steps {
                script {
                    if (env.NODE_NAME in ['built-in', 'master']) {
                        error 'Triage must not run on the controller.'
                    }
                }
                sh 'rm -rf out && python3 -m venv .venv && .venv/bin/pip install --quiet -r requirements.txt'
            }
        }

        /** Run the agent and write out/result.json. This stage never sees a webhook or a token that can write. */
        stage('Triage') {
            steps {
                // On any error, still go on and report "triage failed".
                catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                    script {
                        runAgent('triage.run')
                    }
                }
            }
        }

        /** Auto-fix, for the repos that turned it on: an agent proposes a change, then a script opens the PR. */
        stage('Fix') {
            steps {
                // Whatever goes wrong here, the diagnosis is still sent.
                catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                    script {
                        runAgent('triage.fix propose')
                        if (fixStatus() == 'proposed' && !params.DRY_RUN) {
                            writeToGitHub('open')
                        }
                    }
                }
            }
        }

        /** Send the new pull request, or else the diagnosis. This stage never sees the Claude login. */
        stage('Notify') {
            steps {
                script {
                    // Nobody was told, so the next failure must not count as a repeat.
                    if (sendMessages('') == 0) {
                        forgetFailure()
                    }
                }
            }
        }

        /** Run the repo's own tests on the fix, in the job that config/triage.json names for this repo. */
        stage('Test the fix') {
            steps {
                // Without a result, the fix is not merged.
                catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                    script {
                        if (fixStatus() == 'opened') {
                            runTests()
                        }
                    }
                }
            }
        }

        /** A second agent reviews the pull request, unless its tests failed. Then a script merges it, or leaves it for a person. */
        stage('Review and merge') {
            steps {
                script {
                    if (fixStatus() == 'opened') {
                        catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                            runAgent('triage.fix review')
                        }
                        // Runs after a failed review too, to say on the pull request that it was not merged.
                        catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
                            writeToGitHub('merge')
                        }
                        // If the same error comes back after a merge, people must hear about it.
                        if (fixStatus() == 'merged') {
                            forgetFailure()
                        }
                        sendMessages(' --outcome')
                    }
                }
            }
        }
    }

    post {
        always {
            archiveArtifacts artifacts: 'out/**', allowEmptyArchive: true
        }
    }
}

/**
 * Run a command that starts Claude. It gets the Claude login and tokens that can only read.
 *
 * @param command Python module and its first argument, always our own words
 */
void runAgent(String command) {
    withCredentials([
        usernamePassword(credentialsId: 'triage-jenkins-reader', usernameVariable: 'JENKINS_USER', passwordVariable: 'JENKINS_API_TOKEN'),
        string(credentialsId: 'triage-github-reader', variable: 'GITHUB_PERSONAL_ACCESS_TOKEN'),
        string(credentialsId: 'triage-claude', variable: "${env.TRIAGE_CLAUDE_AUTH ?: 'ANTHROPIC_API_KEY'}")
    ]) {
        sh 'export TRIAGE_STATE_DIR="${TRIAGE_STATE_DIR:-$HOME/.jenkins-triage}"; ' +
            '.venv/bin/python -m ' + command + ' --out out --job "$FAILED_JOB" --build "$FAILED_BUILD"' +
            ' --repo "$FAILED_REPO" --commit "$FAILED_COMMIT"'
    }
}

/**
 * Run an auto-fix step that changes GitHub. It gets the only token that can write, and never starts Claude.
 *
 * @param step open or merge
 */
void writeToGitHub(String step) {
    withCredentials([string(credentialsId: 'triage-github-writer', variable: 'AUTOFIX_GITHUB_TOKEN')]) {
        sh '.venv/bin/python -m triage.fix ' + step + ' --out out --job "$FAILED_JOB" --build "$FAILED_BUILD"' +
            ' --repo "$FAILED_REPO" --commit "$FAILED_COMMIT"'
    }
}

/**
 * Test the fix, then have the harness look up the result. It does not trust this function: it asks
 * Jenkins how the build ended and which commit it tested.
 */
void runTests() {
    List target = sh(script: '.venv/bin/python -m triage.fix test-job --out out', returnStdout: true).trim().readLines()
    if (target.size() != 2) {
        echo 'No test job is set for this repo, so the fix will not be merged.'
        return
    }
    def run = null
    // Stopping the wait also stops the test build.
    timeout(time: 15, unit: 'MINUTES') {
        run = build(job: '/' + target[1], wait: true, propagate: false, parameters: [string(name: 'COMMIT', value: target[0])])
    }
    withCredentials([usernamePassword(credentialsId: 'triage-jenkins-reader', usernameVariable: 'JENKINS_USER', passwordVariable: 'JENKINS_API_TOKEN')]) {
        withEnv(["TEST_BUILD=${run.number}"]) {
            sh '.venv/bin/python -m triage.fix tested --test-build "$TEST_BUILD" --out out --job "$FAILED_JOB"' +
                ' --build "$FAILED_BUILD" --repo "$FAILED_REPO" --commit "$FAILED_COMMIT"'
        }
    }
}

/**
 * Read how far the auto-fix got.
 *
 * @return the status in out/fix.json, or none
 */
String fixStatus() {
    return sh(script: '.venv/bin/python -m triage.fix status --out out', returnStdout: true).trim()
}

/**
 * Forget this failure, so that the next one with the same error is triaged again.
 */
void forgetFailure() {
    sh 'export TRIAGE_STATE_DIR="${TRIAGE_STATE_DIR:-$HOME/.jenkins-triage}"; ' +
        '[ ! -f out/result.json ] || .venv/bin/python -m triage.dedupe out/result.json'
}

/**
 * Send a message to each target, one at a time, so a missing credential stops only its own target.
 *
 * @param extra more arguments for the notifier, always our own words
 * @return how many targets took the message
 */
int sendMessages(String extra) {
    String common = '.venv/bin/python -m triage.notify --result out/result.json --fix out/fix.json' +
        ' --job "$FAILED_JOB" --build "$FAILED_BUILD" --repo "$FAILED_REPO"' + extra
    if (params.DRY_RUN) {
        sh common + ' --dry-run out/payloads'
        return 0
    }
    int sent = 0
    String targets = sh(script: common + ' --list-targets', returnStdout: true).trim()
    for (String line in targets.readLines()) {
        String[] target = line.trim().split(' ')
        catchError(buildResult: 'UNSTABLE', stageResult: 'FAILURE') {
            withCredentials([string(credentialsId: target[1], variable: target[2])]) {
                withEnv(["TRIAGE_TARGET=${target[0]}"]) {
                    sh common + ' --target "$TRIAGE_TARGET"'
                }
            }
            sent++
        }
    }
    return sent
}
