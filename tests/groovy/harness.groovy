// Runs vars/triageFailure.groovy with stand-ins for the Jenkins steps.
// Usage: harness.groovy <script> <json: env, args, fail>. Prints what happened.
import groovy.json.JsonOutput
import groovy.json.JsonSlurper

def input = new JsonSlurper().parseText(args[1])
def seen = [builds: [], echoes: [], threw: null]
def steps = new Binding([
    env   : input.env,
    echo  : { seen.echoes << it.toString() },
    string: { Map m -> [(m.name): m.value] },
    build : { Map m ->
        if (input.fail) { throw new RuntimeException('No item named jenkins-triage found') }
        seen.builds << [job: m.job, wait: m.wait, propagate: m.propagate, parameters: m.parameters.sum()]
    },
])
def script = new GroovyShell(steps).parse(new File(args[0]))
try {
    script.call(input.args ?: [:])
} catch (Throwable t) {
    seen.threw = t.toString()
}
println JsonOutput.toJson(seen)
