package ir.viranet

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * City and public address of the server the phone actually reaches through the tunnel.
 * The OpenVPN remote is only the entry; this asks from inside the tunnel, so the answer is the exit.
 * The country is shown only as a flag. The country name is not repeated next to it.
 */
object ExitPlace {
    fun lookup(): String {
        var last: Exception? = null
        for (url in listOf("https://ipwho.is/", "https://ipapi.co/json/")) {
            try { return line(get(url)) } catch (e: Exception) { last = e }
        }
        throw last ?: Exception("مکان سرور خروجی مشخص نشد")
    }

    internal fun line(j: JSONObject): String {
        if (j.has("success") && !j.optBoolean("success")) throw Exception(j.optString("message", "مکان سرور خروجی مشخص نشد"))
        val ip = j.optString("ip").ifBlank { j.optString("query") }
        val cc = j.optString("country_code").ifBlank { j.optString("countryCode") }
        val city = j.optString("city")
        if (!Fmt.looksLikeIp(ip)) throw Exception("آی‌پی خروجی نامعتبر است")
        return listOfNotNull(Fmt.flag(cc), city.ifBlank { null }, ip).joinToString("  ·  ")
    }

    private fun get(url: String): JSONObject {
        val h = URL(url).openConnection() as HttpURLConnection
        try {
            h.instanceFollowRedirects = true
            h.connectTimeout = 8000
            h.readTimeout = 8000
            h.setRequestProperty("Accept", "application/json")
            h.setRequestProperty("User-Agent", "viranet")
            if (h.responseCode != 200) throw Exception("مکان سرور خروجی مشخص نشد")
            val text = h.inputStream.bufferedReader().use { it.readText() }
            if (text.length > 20000) throw Exception("پاسخ مکان بیش از حد بزرگ است")
            return JSONObject(text)
        } finally { h.disconnect() }
    }
}
