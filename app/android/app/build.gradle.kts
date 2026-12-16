import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// The UnifiedPush connector depends on `tink` and flutter_secure_storage on `tink-android`.
// Both hold the same classes, so only the Android artifact is kept, at the newer version.
configurations.all {
    val tink = "com.google.crypto.tink:tink-android:1.24.0"
    resolutionStrategy {
        force(tink)
        dependencySubstitution {
            substitute(module("com.google.crypto.tink:tink")).using(module(tink))
        }
    }
}

// Release signing is read from android/key.properties (git-ignored). See
// key.properties.example. Without it the release build falls back to the debug key.
val keyPropertiesFile = rootProject.file("key.properties")
val keyProperties = Properties()
if (keyPropertiesFile.exists()) {
    keyPropertiesFile.inputStream().use { keyProperties.load(it) }
}

android {
    buildFeatures {
        resValues = true
    }

    namespace = "io.github.opendong.dongino"
    compileSdk = 36
    ndkVersion = flutter.ndkVersion

    compileOptions {
        // Required by flutter_local_notifications.
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "io.github.opendong.dongino"
        minSdk = 26
        targetSdk = 36
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    flavorDimensions += "distribution"
    productFlavors {
        // No Google services (UnifiedPush, OSM-compatible maps).
        create("foss") {
            dimension = "distribution"
        }
        // Google Play build; FCM is added in a later epic.
        create("play") {
            dimension = "distribution"
        }
        // Cafe Bazaar build: the only one with the store's billing library and its
        // permission (ADR-0011). Build it with --dart-define=BILLING=bazaar.
        create("bazaar") {
            dimension = "distribution"
            proguardFile("proguard-bazaar.pro")
        }
    }

    signingConfigs {
        if (keyPropertiesFile.exists()) {
            create("release") {
                keyAlias = keyProperties.getProperty("keyAlias")
                keyPassword = keyProperties.getProperty("keyPassword")
                storeFile = keyProperties.getProperty("storeFile")?.let { file(it) }
                storePassword = keyProperties.getProperty("storePassword")
            }
        }
    }

    buildTypes {
        debug {
            applicationIdSuffix = ".debug"
            resValue("string", "app_name", "دونگینو دیباگ")
        }
        release {
            resValue("string", "app_name", "دونگینو")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            signingConfig =
                if (keyPropertiesFile.exists()) {
                    signingConfigs.getByName("release")
                } else {
                    logger.warn(
                        "WARNING: android/key.properties not found; " +
                            "signing the release build with the DEBUG key.",
                    )
                    signingConfigs.getByName("debug")
                }
        }
    }
}

// Release APKs are downloaded from the website as one file, so keep that file small:
// - native libraries are compressed (Android unpacks them at install time);
// - x86_64 is left out, since phones are ARM. Debug builds keep it for emulators.
// Excluded here, not with abiFilters: the Flutter plugin puts all its ABIs in
// defaultConfig, and a build type can only add to that list.
androidComponents {
    onVariants(selector().withBuildType("release")) { variant ->
        variant.packaging.jniLibs.useLegacyPackaging.set(true)
        variant.packaging.jniLibs.excludes.add("lib/x86_64/**")
    }
}

flutter {
    source = "../.."
}

dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs:2.1.4")
    // Poolakey (Apache-2.0), Cafe Bazaar's billing SDK. bazaarImplementation: foss and play
    // do not even resolve it.
    "bazaarImplementation"("com.github.cafebazaar.Poolakey:poolakey:2.3.0")
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}
