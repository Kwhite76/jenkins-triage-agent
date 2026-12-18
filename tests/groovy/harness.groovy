/**
 * Runs vars/triageFailure.groovy with stand-ins for the Jenkins steps.
 *
 * Usage: harness.groovy <script> <json>. The JSON has env (the build's
 * variables), args (arguments for the step), fail (make the build step throw)
 * and causes (what started the build, or null if Jenkins won't say). It prints JSON with builds, echoes and threw.
 */
import groovy.json.JsonOutput
import groovy.json.JsonSlurper

/** What the test asked for. */
def input = new JsonSlurper().parseText(args[1])
/** What the script did. */
def seen = [builds: [], echoes: [], threw: null]
/** The stand-in steps and variables. */
def steps = new Binding([
    env   : input.env,
    echo  : { seen.echoes << it.toString() },
    string: { Map m -> [(m.name): m.value] },
    currentBuild: [getBuildCauses: {
        if (input.causes == null) { throw new RuntimeException('not allowed') }
        return input.causes
    }],
    build : { Map m ->
        if (input.fail) { throw new RuntimeException('No item named jenkins-triage found') }
        seen.builds << [job: m.job, wait: m.wait, propagate: m.propagate, parameters: m.parameters.sum()]
    },
])
/** The shared library step, ready to call. */
def script = new GroovyShell(steps).parse(new File(args[0]))
try {
    script.call(input.args ?: [:])
} catch (Throwable t) {
    seen.threw = t.toString()
}
println JsonOutput.toJson(seen)
