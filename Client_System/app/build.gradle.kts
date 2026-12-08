plugins { id("com.android.application") }

android {
    namespace = "com.haddol7.mission"
    compileSdk = 36
    buildToolsVersion = "36.1.0"

    defaultConfig {
        applicationId = "com.haddol7.mission"
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "0.1"
        val service = providers.gradleProperty("missionServiceUrl").orElse("").get()
        require(service.isEmpty() || service.matches(Regex("https://[A-Za-z0-9.-]+(:[0-9]+)?/?")))
        buildConfigField("String", "SERVICE_URL", "\"" + service + "\"")
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        resValue("string", "app_name", "사진 미션")
    }

    flavorDimensions += "installation"
    productFlavors {
        create("standard") { dimension = "installation" }
        create("host") {
            dimension = "installation"
            applicationIdSuffix = ".host"
            resValue("string", "app_name", "사진 미션 팀장")
        }
        create("member") {
            dimension = "installation"
            applicationIdSuffix = ".member"
            resValue("string", "app_name", "사진 미션 팀원")
        }
    }

    buildFeatures {
        buildConfig = true
        resValues = true
    }
    sourceSets.getByName("main").assets.srcDir("../../Service_System/missions/static/missions/treasure")

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation("org.osmdroid:osmdroid-android:6.1.20")
    implementation("io.github.webrtc-sdk:android:150.7871.01")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("junit:junit:4.13.2")
}
