plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

// Release talks to production, debug to staging. -PnavideServerUrl=<url> overrides both;
// -PnavideServerUrl= (empty) runs the demo computer instead (debug only: a release fails).
val serverUrlOverride: String? = providers.gradleProperty("navideServerUrl").orNull
val releaseServerUrl: String = serverUrlOverride ?: "wss://server.navide.dev/ws"
val debugServerUrl: String = serverUrlOverride ?: "wss://server-staging.navide.dev/ws"

// Release signing comes from the publisher's own ~/.gradle/gradle.properties (never this repo):
// navideUploadStoreFile, navideUploadStorePassword, navideUploadKeyAlias, navideUploadKeyPassword.
// Without them a release build is left unsigned.
val uploadStoreFile: String? = providers.gradleProperty("navideUploadStoreFile").orNull

android {
    namespace = "dev.navide.mobile"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.navide.mobile"
        minSdk = 28
        targetSdk = 36
        // Every upload to the store needs a higher versionCode: pass -PnavideVersionCode=<n>.
        versionCode = providers.gradleProperty("navideVersionCode").orElse("1").get().toInt()
        versionName = "0.1.0"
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
            // Staging by default; -PnavideServerUrl= (empty) gives the demo computer (MockTransport).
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
    testImplementation(libs.junit)
}
