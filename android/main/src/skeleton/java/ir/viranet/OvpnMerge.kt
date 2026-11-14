package ir.viranet

/**
 * One user-facing row may hold several .ovpn profiles for the same server (for example s7: TCP 70 and UDP 71).
 * When the profiles differ only in their remote/proto lines, they are folded into one profile with several
 * `remote` lines so OpenVPN itself tries each transport in order. No user setting is involved.
 * Pure string logic (no Android types) so it can be unit tested on the JVM.
 */
object OvpnMerge {
    /** Seconds OpenVPN waits on one remote before moving to the next one. */
    const val PER_REMOTE_TIMEOUT = 15

    private val remoteRe = Regex("""^\s*remote\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?\s*$""")
    private val protoRe = Regex("""^\s*proto\s+(\S+)\s*$""")
    private val timeoutRe = Regex("""^\s*(connect-timeout|server-poll-timeout)\s+\S+\s*$""")

    private class Parsed(val remotes: List<String>, val rest: List<String>, val firstRemoteAt: Int)

    private fun parse(text: String): Parsed? {
        val lines = text.replace("\r\n", "\n").replace('\r', '\n').split('\n')
        var proto: String? = null
        for (l in lines) protoRe.matchEntire(l)?.let { proto = it.groupValues[1] }
        val remotes = ArrayList<String>(); val rest = ArrayList<String>(); var first = -1
        for (l in lines) {
            val m = remoteRe.matchEntire(l)
            if (m != null) {
                if (first < 0) first = rest.size
                val host = m.groupValues[1]
                val port = m.groupValues[2].ifBlank { "1194" }
                val p = m.groupValues[3].ifBlank { proto ?: "" }
                remotes.add(listOf("remote", host, port, p).filter { it.isNotBlank() }.joinToString(" "))
                continue
            }
            if (protoRe.matches(l) || timeoutRe.matches(l)) continue
            rest.add(l.trimEnd())
        }
        if (remotes.isEmpty()) return null
        return Parsed(remotes, rest, if (first < 0) 0 else first)
    }

    private fun body(p: Parsed) = p.rest.filter { it.isNotBlank() && !it.trimStart().startsWith("#") && !it.trimStart().startsWith(";") }

    /**
     * Returns one profile text that tries every transport of [texts] in order, or null when the profiles
     * carry different keys/settings and cannot share one OpenVPN session. A single profile is returned as-is.
     */
    fun merge(texts: List<String>): String? {
        val list = texts.filter { it.isNotBlank() }
        if (list.isEmpty()) return null
        if (list.size == 1) return list[0]
        val parsed = list.map { parse(it) ?: return null }
        val base = body(parsed[0])
        if (parsed.any { body(it) != base }) return null
        val remotes = LinkedHashSet<String>()
        parsed.forEach { remotes.addAll(it.remotes) }
        if (remotes.size == 1) return list[0]
        val head = parsed[0]
        val out = ArrayList<String>(head.rest.size + remotes.size + 1)
        out.addAll(head.rest.subList(0, head.firstRemoteAt))
        out.addAll(remotes)
        out.add("connect-timeout $PER_REMOTE_TIMEOUT")
        out.addAll(head.rest.subList(head.firstRemoteAt, head.rest.size))
        return out.joinToString("\n")
    }

    /** "host:port/proto" of each remote, for status text and tests. */
    fun remotesOf(text: String): List<String> = parse(text)?.remotes?.map {
        val p = it.split(' '); p[1] + ":" + p[2] + (if (p.size > 3) "/" + p[3] else "")
    } ?: emptyList()
}
