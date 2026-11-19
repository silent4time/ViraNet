package ir.viranet

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * Country, city and public address of the server the phone actually reaches through the tunnel.
 * The OpenVPN remote is only the entry; this asks from inside the tunnel, so the answer is the exit.
 */
object ExitPlace {
    private val names = mapOf(
        "DE" to "آلمان", "NL" to "هلند", "FR" to "فرانسه", "GB" to "بریتانیا", "US" to "آمریکا",
        "TR" to "ترکیه", "AE" to "امارات", "SG" to "سنگاپور", "FI" to "فنلاند", "SE" to "سوئد",
        "CA" to "کانادا", "JP" to "ژاپن", "KR" to "کره", "HK" to "هنگ‌کنگ", "AU" to "استرالیا",
        "IR" to "ایران", "RU" to "روسیه", "UA" to "اوکراین", "PL" to "لهستان", "RO" to "رومانی",
        "BG" to "بلغارستان", "IT" to "ایتالیا", "ES" to "اسپانیا", "CH" to "سوئیس", "AT" to "اتریش",
        "IN" to "هند", "BR" to "برزیل"
    )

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
        val country = names[cc.uppercase()] ?: j.optString("country").ifBlank { j.optString("country_name") }
        val city = j.optString("city")
        if (!Fmt.looksLikeIp(ip)) throw Exception("آی‌پی خروجی نامعتبر است")
        val where = listOf(country, city).filter { it.isNotBlank() }.joinToString("، ")
        return listOfNotNull(Fmt.flag(cc), where.ifBlank { null }, ip).joinToString("  ·  ")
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
