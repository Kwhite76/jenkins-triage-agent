/**
 * Runs the Jenkinsfile's stages with stand-ins for the Jenkins steps.
 *
 * Usage: pipeline.groovy <Jenkinsfile> <json>. The JSON has env, params,
 * statuses (what "fix status" answers, in turn) and fail (text of a command
 * that should fail) and testJob (what "fix test-job" prints). It prints JSON with commands, where each has its stage,
 * the command and the credentials it could see, and threw.
 *
 * Jenkins itself is stricter, so this proves the logic and not the syntax rules.
 */
import groovy.json.JsonOutput
import groovy.json.JsonSlurper

/** What the test asked for. */
def input = new JsonSlurper().parseText(args[1])
/** What the pipeline did. */
def seen = [commands: [], builds: [], threw: null]
/** The current stage, and the credentials in scope. */
def now = [stage: '', logins: []]

/** The answers to sh, when the pipeline reads what a command prints. */
def output = { String command ->
    if (command.contains('triage.fix status')) { return input.statuses.remove(0) + '\n' }
    if (command.contains('triage.fix test-job')) { return input.testJob }
    if (command.contains('--list-targets')) {
        return 'slack-ci triage-slack-webhook HOOK_SLACK\ndiscord-ci triage-discord-webhook HOOK_DISCORD\n'
    }
    return ''
}
/** Runs a nested block. Steps in it are found in the script's own variables. */
def run = { Closure body -> body.call() }
/** The stand-in steps. Settings that do not matter here do nothing. */
def steps = [
    env             : input.env,
    params          : input.params,
    pipeline        : run,
    stages          : run,
    steps           : run,
    script          : run,
    agent           : { Object ignored -> },
    options         : { Closure ignored -> },
    parameters      : { Closure ignored -> },
    environment     : { Closure ignored -> },
    post            : { Closure ignored -> },
    stage           : { String name, Closure body -> now.stage = name; body.call() },
    string          : { Map m -> m.credentialsId ?: m },
    echo            : { Object ignored -> },
    timeout         : { Map ignored, Closure body -> body.call() },
    build           : { Map m ->
        seen.builds << [stage: now.stage, logins: new ArrayList(now.logins), settings: m]
        seen.commands << [stage: now.stage, command: "-m triage.fix TESTS", logins: new ArrayList(now.logins)]
        if (input.fail == 'TESTS') { throw new RuntimeException('No item named demo/shop-check found') }
        return [number: 5]
    },
    usernamePassword: { Map m -> m.credentialsId },
    withEnv         : { List ignored, Closure body -> body.call() },
    error           : { String text -> throw new RuntimeException(text) },
    withCredentials : { List ids, Closure body ->
        now.logins += ids
        try { body.call() } finally { now.logins -= ids }
    },
    catchError      : { Map ignored, Closure body ->
        try { body.call() } catch (RuntimeException e) { seen.commands << [stage: now.stage, caught: e.message] }
    },
    sh              : { Object what ->
        String command = what instanceof Map ? what.script : what
        seen.commands << [stage: now.stage, command: command, logins: new ArrayList(now.logins)]
        if (input.fail && command.contains(input.fail)) { throw new RuntimeException('exit code 1') }
        return what instanceof Map ? output(command) : null
    },
]
try {
    new GroovyShell(new Binding(steps)).parse(new File(args[0])).run()
} catch (Throwable t) {
    seen.threw = t.toString()
}
println JsonOutput.toJson(seen)
