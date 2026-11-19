import java.security.MessageDigest
import java.util.zip.ZipFile
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.provider.Property
import org.gradle.api.tasks.Input
import org.gradle.api.tasks.InputDirectory
import org.gradle.api.tasks.OutputDirectory
import org.gradle.api.tasks.TaskAction
import org.gradle.api.tasks.TaskProvider

/*
 * Copyright (c) 2012-2016 Arne Schwabe
 * Distributed under the GNU GPL v2 with additional terms. For full terms see the file doc/LICENSE.txt
 */

plugins {
    alias(libs.plugins.android.application)
}

/**
 * viranet: the real account backend. Release builds bake it into assets/config.json unless -PviranetBackendUrl
 * overrides it; debug builds keep the placeholder so unit tests never reach the network. 0.4.8/0.4.9 were released
 * with the placeholder (built without -PviranetBackendUrl), so login said «ورود در این نسخه فعال نیست».
 */
val viranetReleaseBackend = "https://viranet.silentping.site"
val viranetPlaceholderBackend = "https://vpn.example.com"
fun viranetBackendOverride(): String? =
    (project.findProperty("viranetBackendUrl") ?: project.findProperty("viraBackendUrl"))?.toString()?.trim()?.ifEmpty { null }
fun obtainTestBuildType(): String {
    var result = "debug";

    if (project.hasProperty("testBuildType")) {
        result = project.property("testBuildType").toString()
    }
    return result
}

android {
    buildFeatures {
        aidl = true
        buildConfig = true
    }
    namespace = "de.blinkt.openvpn"
    compileSdk = 37
    //compileSdkPreview = "UpsideDownCake"

    // Also update runcoverity.sh
    ndkVersion = "30.0.14904198"

    defaultConfig {
        minSdk = 23
        targetSdk = 37
        //targetSdkPreview = "UpsideDownCake"
        versionCode = 604
        versionName = "0.6.4"
        // applicationId stays ir.viravpn.app so an existing install can upgrade. viraPackage remains a read alias.
        applicationId = (project.findProperty("viranetPackage") ?: project.findProperty("viraPackage") ?: "ir.viravpn.app").toString()
        manifestPlaceholders["viraAppName"] = (project.findProperty("viranetAppName") ?: project.findProperty("viraAppName") ?: "viranet").toString()
        buildConfigField("String", "VIRA_BACKEND", "\"" + (viranetBackendOverride() ?: viranetPlaceholderBackend) + "\"")
        ndk { abiFilters += listOf("armeabi-v7a", "arm64-v8a") }
        externalNativeBuild {
            cmake {
                //arguments+= "-DCMAKE_VERBOSE_MAKEFILE=1"
            }
        }
    }

    androidResources {
        generateLocaleConfig = true
    }

    externalNativeBuild {
        cmake {
            path = File("${projectDir}/src/main/cpp/CMakeLists.txt")
        }
    }

    sourceSets {
        getByName("main") {
            assets.directories.add("build/ovpnassets")
        }

        create("ui") {}

        create("skeleton") {}

        getByName("debug") {}

        getByName("release") {}
    }

    signingConfigs {
        create("release") {
            // ~/.gradle/gradle.properties
            val keystoreFile: String? = project.findProperty("keystoreFile")?.toString()
            storeFile = keystoreFile?.let { file(it) }
            storePassword = project.findProperty("keystorePassword")?.toString()
            keyPassword = project.findProperty("keystoreAliasPassword")?.toString()
            keyAlias = project.findProperty("keystoreAlias")?.toString()
            enableV1Signing = true
            enableV2Signing = true
        }

        create("releaseOvpn2") {
            // ~/.gradle/gradle.properties
            val keystoreO2File: String? = project.findProperty("keystoreO2File")?.toString()
            storeFile = keystoreO2File?.let { file(it) }
            val keystoreO2Password: String? = project.findProperty("keystoreO2Password")?.toString()
            storePassword = keystoreO2Password
            val keystoreO2AliasPassword: String? = project.findProperty("keystoreO2AliasPassword")?.toString()
            keyPassword = keystoreO2AliasPassword
            val keystoreO2Alias: String? = project.findProperty("keystoreO2Alias")?.toString()
            keyAlias = keystoreO2Alias
            enableV1Signing = true
            enableV2Signing = true
        }

    }

    lint {
        enable += setOf(
            "BackButton",
            "EasterEgg",
            "StopShip",
            "IconExpectedSize",
            "GradleDynamicVersion",
            "NewerVersionAvailable"
        )
        checkOnly += setOf("ImpliedQuantity", "MissingQuantity")
        disable += setOf("MissingTranslation", "UnsafeNativeCodeLocation")
    }


    flavorDimensions += listOf("implementation", "ovpnimpl")

    productFlavors {
        create("ui") {
            dimension = "implementation"
        }

        create("skeleton") {
            dimension = "implementation"
        }

        create("ovpn23") {
            dimension = "ovpnimpl"
            buildConfigField("boolean", "openvpn3", "true")
        }

        create("ovpn2") {
            dimension = "ovpnimpl"
//            versionNameSuffix = "-o2"
            buildConfigField("boolean", "openvpn3", "false")
        }
    }

    buildTypes {
        getByName("release") {
            buildConfigField("String", "VIRA_BACKEND", "\"" + (viranetBackendOverride() ?: viranetReleaseBackend) + "\"")
            if (project.hasProperty("viranetUnsigned")) {
                // viranet: produce an unsigned release APK; it is signed afterwards with the official key (apksigner).
                logger.warn("property viranetUnsigned set, release APK is left unsigned")
                signingConfig = null
            } else if (project.hasProperty("icsopenvpnDebugSign")) {
                logger.warn("property icsopenvpnDebugSign set, using debug signing for release")
                signingConfig = android.signingConfigs.getByName("debug")
            } else {
                productFlavors["ovpn23"].signingConfig = signingConfigs.getByName("release")
                productFlavors["ovpn2"].signingConfig = signingConfigs.getByName("releaseOvpn2")
            }

            optimization {
                enable = false
            }
        }
        getByName("debug")
        {
            optimization {
                enable = false
            }
        }
    }

    testBuildType = obtainTestBuildType()

    testOptions {
        // viranet: Robolectric tests read the baked assets (config.json, servers/*.json, fonts) and render layouts.
        unitTests.isIncludeAndroidResources = true
    }

    compileOptions {
        targetCompatibility = JavaVersion.VERSION_17
        sourceCompatibility = JavaVersion.VERSION_17
    }

    /* Disable due to https://issuetracker.google.com/issues/402800800 */
    splits {
        abi {
            isEnable = false
            reset()
            include("armeabi-v7a", "arm64-v8a")
            isUniversalApk = true
        }
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }

    bundle {
        codeTransparency {
            signing {
                val keystoreTPFile: String? = project.findProperty("keystoreTPFile")?.toString()
                storeFile = keystoreTPFile?.let { file(it) }
                val keystoreTPPassword: String? = project.findProperty("keystoreTPPassword")?.toString()
                storePassword = keystoreTPPassword
                val keystoreTPAliasPassword: String? = project.findProperty("keystoreTPAliasPassword")?.toString()
                keyPassword = keystoreTPAliasPassword
                val keystoreTPAlias: String?= project.findProperty("keystoreTPAlias")?.toString()
                keyAlias = keystoreTPAlias

                if (keystoreTPFile?.isEmpty()
                        ?: true
                ) println("keystoreTPFile not set, disabling transparency signing")
                if (keystoreTPPassword?.isEmpty()
                        ?: true
                ) println("keystoreTPPassword not set, disabling transparency signing")
                if (keystoreTPAliasPassword?.isEmpty()
                        ?: true
                ) println("keystoreTPAliasPassword not set, disabling transparency signing")
                if (keystoreTPAlias?.isEmpty()
                        ?: true
                ) println("keyAlias not set, disabling transparency signing")

            }
        }
    }
}

var swigcmd = "swig"
// Workaround for macOS(arm64) and macOS(intel) since it otherwise does not find swig and
// I cannot get the Exec task to respect the PATH environment :(
if (file("/opt/homebrew/bin/swig").exists()) swigcmd = "/opt/homebrew/bin/swig"
else if (file("/usr/local/bin/swig").exists()) swigcmd = "/usr/local/bin/swig"


abstract class GenerateSwigTask : Exec() {
    @get:OutputDirectory
    abstract val outputDir: DirectoryProperty
}

fun registerGenSwigTask(variantName: String, variantDirName: String): TaskProvider<GenerateSwigTask> {
    val baseDir = layout.buildDirectory.dir("generated/source/ovpn3swig/${variantDirName}")

    val genTask = tasks.register<GenerateSwigTask>("generateOpenVPN3Swig${variantName}") {
        val genDir = baseDir.get().asFile.resolve("net/openvpn/ovpn3")
        outputDir.set(baseDir)

        doFirst {
            mkdir(genDir)
        }
        commandLine(
            listOf(
                swigcmd,
                "-outdir",
                genDir.absolutePath,
                "-outcurrentdir",
                "-c++",
                "-java",
                "-package",
                "net.openvpn.ovpn3",
                "-Isrc/main/cpp/openvpn3/client",
                "-Isrc/main/cpp/openvpn3/",
                "-DOPENVPN_PLATFORM_ANDROID",
                "-o",
                "${genDir}/ovpncli_wrap.cxx",
                "-oh",
                "${genDir}/ovpncli_wrap.h",
                "src/main/cpp/openvpn3/client/ovpncli.i"
            )
        )
        inputs.files("src/main/cpp/openvpn3/client/ovpncli.i")

    }
    return genTask
}

/*
 * viranet: assets/config.json and the baked server packs (assets/servers/<group>.json) are generated from
 * backend/seed at build time. Two versions share one signing identity and applicationId:
 *   -PviranetServerGroup=mr     product 19 / new accounts: mr.novinland.xyz TCP 1370 + UDP 1360 (two connections)
 *   -PviranetServerGroup=s1s7   other products: s1..s7.novinland.xyz, s7 = one row with TCP 70 + UDP 71
 * Without the property (0.5.0 default, one app for everyone) both packs are baked and config.json has
 * server_group "auto": the app shows the pack of the account's group from the backend login reply (product 19 = mr,
 * others = s1s7). The offline builder can still pin one group. No token or signing material is written here.
 */
abstract class BakeViranetAssetsTask : DefaultTask() {
    @get:InputDirectory abstract val seedDir: DirectoryProperty
    @get:Input abstract val serverGroup: Property<String>
    @get:Input abstract val backendUrl: Property<String>
    @get:Input abstract val appName: Property<String>
    /** Release: fail the build instead of shipping an APK whose login can never work. */
    @get:Input abstract val requireRealBackend: Property<Boolean>
    /** Key passphrase of the .ovpn client keys. Internal: only its SHA-256 is a task input, so the value is not kept in task history. */
    @get:Internal abstract val keyPassphrase: Property<String>
    @get:Input val keyPassphraseSha256: String get() = MessageDigest.getInstance("SHA-256")
        .digest(keyPassphrase.getOrElse("").toByteArray()).joinToString("") { "%02x".format(it) }
    @get:OutputDirectory abstract val outputDir: DirectoryProperty

    @TaskAction
    fun bake() {
        val url = backendUrl.get().trim()
        val host = url.substringAfter("://").substringBefore('/').substringBefore(':').lowercase()
        val real = (url.startsWith("https://") || url.startsWith("http://")) && host.isNotBlank() &&
            host != "example.com" && !host.endsWith(".example.com")
        if (requireRealBackend.get() && !real)
            throw GradleException("viranet: release build without a real backend URL ('$url'); login would show «ورود در این نسخه فعال نیست». Set -PviranetBackendUrl=https://...")
        val out = outputDir.get().asFile
        out.deleteRecursively(); out.resolve("servers").mkdirs()
        val seeds = seedDir.get().asFile
        val faDigits = "۰۱۲۳۴۵۶۷۸۹"
        fun fa(n: Int) = n.toString().map { faDigits[it - '0'] }.joinToString("")
        // Rows of each group: (row number, seed files). s7 is one server with two transports.
        val packs = linkedMapOf(
            "mr" to listOf(1 to listOf("new-1"), 2 to listOf("new-2")),
            "s1s7" to (1..6).map { it to listOf("old-$it") } + listOf(7 to listOf("old-7", "old-8"))
        )
        val pinned = serverGroup.get()
        require(pinned in setOf("", "mr", "s1s7")) { "viranetServerGroup must be mr or s1s7" }
        for ((group, rows) in packs) {
            if (pinned.isNotEmpty() && pinned != group) continue
            val servers = rows.map { (n, files) ->
                val ovpns = files.map { f ->
                    val t = seeds.resolve("$f.ovpn").readText()
                    require("remote " in t && "<ca>" in t) { "seed $f.ovpn is not a usable profile" }
                    t
                }
                val host = Regex("""(?m)^\s*remote\s+(\S+)""").find(ovpns[0])?.groupValues?.get(1)?.lowercase()
                val place = mapOf(
                    "mr.novinland.xyz" to listOf("91.223.146.13", "IR", "ایران", "تهران"),
                    "s1.novinland.xyz" to listOf("91.223.146.5", "IR", "ایران", "تهران"),
                    "s2.novinland.xyz" to listOf("91.223.146.6", "IR", "ایران", "تهران"),
                    "s3.novinland.xyz" to listOf("91.223.146.3", "IR", "ایران", "تهران"),
                    "s4.novinland.xyz" to listOf("5.202.161.126", "IR", "ایران", "تهران"),
                    "s5.novinland.xyz" to listOf("91.223.146.11", "IR", "ایران", "تهران"),
                    "s6.novinland.xyz" to listOf("91.223.146.10", "IR", "ایران", "تهران"),
                    "s7.novinland.xyz" to listOf("5.202.161.125", "IR", "ایران", "تهران"),
                )[host]
                mapOf(
                    "id" to n, "name" to "سرور " + fa(n),
                    "country" to (place?.get(1) ?: ""),
                    "country_name" to (place?.get(2) ?: ""),
                    "city" to (place?.get(3) ?: ""),
                    "ip" to (place?.get(0) ?: ""),
                    "ovpns" to ovpns
                )
            }
            val doc = mapOf("format" to "viranet-servers-v1", "group" to group, "servers" to servers)
            out.resolve("servers/$group.json").writeText(groovy.json.JsonOutput.toJson(doc))
        }
        val kp = keyPassphrase.getOrElse("")
        if (kp.isEmpty()) logger.warn("viranet: no key passphrase (-PviranetKeyPassphrase / VIRANET_OVPN_KEY_PASSPHRASE); encrypted .ovpn keys will not open in this build")
        val cfg = mapOf("backend_url" to backendUrl.get(), "app_name" to appName.get(),
            "server_group" to pinned.ifEmpty { "auto" }, "key_passphrase" to kp)
        out.resolve("config.json").writeText(groovy.json.JsonOutput.toJson(cfg))
    }
}

/**
 * viranet: checks the packaged release APK itself (not the sources): assets/config.json has a real backend URL,
 * the .ovpn key passphrase and the pinned server pack. Runs after assemble<Variant>Release.
 */
abstract class VerifyViranetApkTask : DefaultTask() {
    @get:InputDirectory abstract val apkDir: DirectoryProperty
    @get:Input abstract val serverGroup: Property<String>

    @TaskAction
    fun verify() {
        val apks = apkDir.get().asFile.listFiles { f -> f.name.endsWith(".apk") }.orEmpty()
        if (apks.isEmpty()) throw GradleException("viranet verify: no APK in ${apkDir.get().asFile}")
        for (apk in apks) ZipFile(apk).use { z ->
            fun text(n: String) = z.getEntry(n)?.let { e -> z.getInputStream(e).readBytes().toString(Charsets.UTF_8) }
                ?: throw GradleException("viranet verify: ${apk.name} has no $n")
            @Suppress("UNCHECKED_CAST")
            val cfg = groovy.json.JsonSlurper().parseText(text("assets/config.json")) as Map<String, Any?>
            val url = cfg["backend_url"]?.toString().orEmpty()
            val host = url.substringAfter("://").substringBefore('/').substringBefore(':').lowercase()
            if (!url.startsWith("https://") || host.isBlank() || host == "example.com" || host.endsWith(".example.com"))
                throw GradleException("viranet verify: ${apk.name} backend_url is '$url' (login would not work)")
            if (cfg["key_passphrase"]?.toString().isNullOrEmpty())
                throw GradleException("viranet verify: ${apk.name} has no .ovpn key passphrase")
            val g = serverGroup.get().ifEmpty { "auto" }
            if (cfg["server_group"] != g) throw GradleException("viranet verify: ${apk.name} server_group ${cfg["server_group"]} != $g")
            for (pack in if (g == "auto") listOf("mr", "s1s7") else listOf(g)) text("assets/servers/$pack.json")
            logger.lifecycle("viranet verify: ${apk.name} OK (backend $host, group $g)")
        }
    }
}

androidComponents {
    onVariants(selector().all()) { variant ->
        val execTask = registerGenSwigTask(variant.name, variant.name.replace("-", "/"))
        variant.sources.java?.addGeneratedSourceDirectory(execTask, GenerateSwigTask::outputDir)
        if (variant.productFlavors.any { it.second == "skeleton" }) {
            val bake = tasks.register<BakeViranetAssetsTask>("bakeViranetAssets" + variant.name.replaceFirstChar { it.uppercase() }) {
                seedDir.set(rootProject.layout.projectDirectory.dir("../backend/seed"))
                serverGroup.set((project.findProperty("viranetServerGroup") ?: "").toString().trim().lowercase())
                val release = variant.buildType == "release"
                backendUrl.set(viranetBackendOverride() ?: if (release) viranetReleaseBackend else viranetPlaceholderBackend)
                requireRealBackend.set(release)
                appName.set((project.findProperty("viranetAppName") ?: project.findProperty("viraAppName") ?: "viranet").toString())
                // Never a literal default: the property wins, else the environment variable, else empty.
                keyPassphrase.set(providers.gradleProperty("viranetKeyPassphrase")
                    .orElse(providers.environmentVariable("VIRANET_OVPN_KEY_PASSPHRASE")).orElse(""))
                outputDir.set(layout.buildDirectory.dir("generated/viranet/${variant.name}"))
            }
            variant.sources.assets?.addGeneratedSourceDirectory(bake, BakeViranetAssetsTask::outputDir)
            if (variant.buildType == "release") {
                val cap = variant.name.replaceFirstChar { it.uppercase() }
                val verify = tasks.register<VerifyViranetApkTask>("verifyViranetApk$cap") {
                    apkDir.set(variant.artifacts.get(com.android.build.api.artifact.SingleArtifact.APK))
                    serverGroup.set((project.findProperty("viranetServerGroup") ?: "").toString().trim().lowercase())
                }
                tasks.configureEach { if (name == "assemble$cap") finalizedBy(verify) }
            }
        }
    }
}

dependencies {
    // https://maven.google.com/web/index.html
    implementation(libs.androidx.annotation)
    implementation(libs.androidx.core.ktx)

    "skeletonImplementation"(libs.kotlin)
    uiImplementation(libs.android.view.material)
    uiImplementation(libs.androidx.activity)
    uiImplementation(libs.androidx.activity.ktx)
    uiImplementation(libs.androidx.appcompat)
    uiImplementation(libs.androidx.cardview)
    uiImplementation(libs.androidx.viewpager2)
    uiImplementation(libs.androidx.constraintlayout)
    uiImplementation(libs.androidx.core.ktx)
    uiImplementation(libs.androidx.fragment.ktx)
    uiImplementation(libs.androidx.lifecycle.runtime.ktx)
    uiImplementation(libs.androidx.lifecycle.viewmodel.ktx)
    uiImplementation(libs.androidx.preference.ktx)
    uiImplementation(libs.androidx.recyclerview)
    uiImplementation(libs.androidx.security.crypto)
    uiImplementation(libs.kotlin)
    uiImplementation(libs.mpandroidchart)
    uiImplementation(libs.square.okhttp)

    testImplementation(libs.androidx.test.core)
    testImplementation(libs.junit)
    testImplementation(libs.kotlin)
    testImplementation(libs.mockito.core)
    testImplementation(libs.robolectric)
    testImplementation(libs.json)
}

fun DependencyHandler.uiImplementation(dependencyNotation: Any): Dependency? =
    add("uiImplementation", dependencyNotation)
