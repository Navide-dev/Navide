plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// Release talks to production; debug runs the demo computer (empty address).
// -PnavideServerUrl=<url> overrides the build type being built, e.g. staging for
// debug: -PnavideServerUrl=wss://server-staging.navide.dev/ws.
val serverUrlOverride: String? = providers.gradleProperty("navideServerUrl").orNull
val releaseServerUrl: String = serverUrlOverride ?: "wss://server.navide.dev/ws"
val debugServerUrl: String = serverUrlOverride ?: ""

// Release signing comes from the publisher's own ~/.gradle/gradle.properties (never this repo):
// navideUploadStoreFile, navideUploadStorePassword, navideUploadKeyAlias, navideUploadKeyPassword.
// Without them a release build is left unsigned.
val uploadStoreFile: String? = providers.gradleProperty("navideUploadStoreFile").orNull

// Push (Firebase Cloud Messaging) needs the Firebase project's google-services.json,
// which is never in this repo: -PnavideGoogleServices=<absolute path> copies it into this
// module (app/google-services.json, ignored by Git) and turns on the google-services
// plugin. Without the property the plugin is not applied and the app builds with push off.
val googleServicesSource: String? = providers.gradleProperty("navideGoogleServices").orNull
if (googleServicesSource != null) {
    val source = File(googleServicesSource)
    if (!source.isAbsolute || !source.isFile) {
        throw GradleException("-PnavideGoogleServices needs the absolute path of a google-services.json file")
    }
    source.copyTo(file("google-services.json"), overwrite = true)
    apply(plugin = "com.google.gms.google-services")
}

android {
    namespace = "dev.navide.mobile"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.navide.mobile"
        minSdk = 28
        targetSdk = 36
        // Every upload to the store needs a higher versionCode: pass -PnavideVersionCode=<n>.
        versionCode = providers.gradleProperty("navideVersionCode").orElse("1").get().toInt()
        versionName = "1.0.0"
    }

    signingConfigs {
        if (uploadStoreFile != null) {
            create("upload") {
                storeFile = file(uploadStoreFile)
                storePassword = providers.gradleProperty("navideUploadStorePassword").get()
                keyAlias = providers.gradleProperty("navideUploadKeyAlias").get()
                keyPassword = providers.gradleProperty("navideUploadKeyPassword").get()
            }
        }
    }

    buildTypes {
        debug {
            // Empty: demo computer (MockTransport).
            buildConfigField("String", "NAVIDE_SERVER_URL", "\"$debugServerUrl\"")
        }
        release {
            buildConfigField("String", "NAVIDE_SERVER_URL", "\"$releaseServerUrl\"")
            if (uploadStoreFile != null) signingConfig = signingConfigs.getByName("upload")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // The shared E2E test vectors (mobile-e2e-v1.json) are read where the desktop side writes them.
    sourceSets["test"].resources.directories += "../../docs/mobile/vectors"

    packaging {
        resources.excludes += setOf("META-INF/versions/9/OSGI-INF/MANIFEST.MF", "META-INF/DEPENDENCIES")
    }
}

// Without a server address a release falls back to the demo computer, so a
// store build given an empty or non-wss:// address fails here instead of shipping it.
val checkReleaseServerUrl by tasks.registering {
    val url = releaseServerUrl
    doLast {
        if (!url.startsWith("wss://")) {
            throw GradleException("A release build needs -PnavideServerUrl=wss://… (got \"$url\")")
        }
    }
}
tasks.matching { it.name == "preReleaseBuild" }.configureEach { dependsOn(checkReleaseServerUrl) }

// The push demo posts notifications from adb for screenshots: it must exist in debug only.
val checkDebugPushDemoManifest by tasks.registering {
    dependsOn("processDebugMainManifest", "processReleaseMainManifest")
    val merged = layout.buildDirectory.dir("intermediates/merged_manifest")
    doLast {
        val debug = merged.get().file("debug/processDebugMainManifest/AndroidManifest.xml").asFile.readText()
        val release = merged.get().file("release/processReleaseMainManifest/AndroidManifest.xml").asFile.readText()
        if (!debug.contains("DebugPushActivity")) throw GradleException("The debug manifest lacks DebugPushActivity")
        if (release.contains("DebugPushActivity")) throw GradleException("The release manifest declares DebugPushActivity")
    }
}
tasks.named("check") { dependsOn(checkDebugPushDemoManifest) }

kotlin {
    jvmToolchain(21)
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.ui.tooling.preview)
    implementation(libs.compose.material3)
    implementation(libs.compose.material.icons.core)
    implementation(libs.glance.appwidget)
    debugImplementation(libs.compose.ui.tooling)
    implementation(libs.camera.camera2)
    implementation(libs.camera.lifecycle)
    implementation(libs.camera.view)
    implementation(libs.mlkit.barcode)
    implementation(libs.okhttp)
    implementation(libs.bouncycastle)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.kotlinx.coroutines.android)
    implementation(platform(libs.firebase.bom))
    implementation(libs.firebase.messaging)
    implementation(libs.androidx.work.runtime.ktx)
    testImplementation(libs.junit)
}
