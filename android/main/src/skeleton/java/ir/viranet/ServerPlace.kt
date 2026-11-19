package ir.viranet

import org.json.JSONObject

/**
 * Country, city and public address of a connection server, shown beside its IP.
 * Known hosts are fixed here so the screen does not ask a geo service. A row that already
 * carries ip/country/city (baked or from the offline builder) wins over this table.
 */
object ServerPlace {
    data class Place(val ip: String, val cc: String, val country: String, val city: String)

    private val hosts = mapOf(
        "mr.novinland.xyz" to Place("91.223.146.13", "IR", "ایران", "تهران"),
        "s1.novinland.xyz" to Place("91.223.146.5", "IR", "ایران", "تهران"),
        "s2.novinland.xyz" to Place("91.223.146.6", "IR", "ایران", "تهران"),
        "s3.novinland.xyz" to Place("91.223.146.3", "IR", "ایران", "تهران"),
        "s4.novinland.xyz" to Place("5.202.161.126", "IR", "ایران", "تهران"),
        "s5.novinland.xyz" to Place("91.223.146.11", "IR", "ایران", "تهران"),
        "s6.novinland.xyz" to Place("91.223.146.10", "IR", "ایران", "تهران"),
        "s7.novinland.xyz" to Place("5.202.161.125", "IR", "ایران", "تهران"),
    )

    private val remoteHost = Regex("""(?m)^\s*remote\s+(\S+)""")

    fun of(row: JSONObject?): Place? {
        if (row == null) return null
        val bakedIp = row.optString("ip").trim()
        val bakedCc = row.optString("country").trim()
        val bakedCountry = row.optString("country_name").trim()
        val bakedCity = row.optString("city").trim()
        if (bakedIp.isNotEmpty() && (bakedCountry.isNotEmpty() || bakedCc.isNotEmpty() || bakedCity.isNotEmpty()))
            return Place(bakedIp, bakedCc, bakedCountry, bakedCity)
        val host = Servers.profilesOf(row).firstNotNullOfOrNull { remoteHost.find(it)?.groupValues?.get(1)?.lowercase() }
        return host?.let { hosts[it] }
    }

    /** Flag, country, city and IP on one line. Missing pieces are skipped. */
    fun beside(p: Place): String {
        val flag = Fmt.flag(p.cc)
        val where = listOf(p.country, p.city).filter { it.isNotBlank() }.joinToString("، ")
        return listOfNotNull(flag, where.ifBlank { null }, p.ip.ifBlank { null }).joinToString("  ·  ")
    }
}
