#!/bin/bash
# Construit build/oreille.apk sans Gradle. Il faut un JDK (17 ou plus) et le SDK Android (build-tools et une platform).
set -euo pipefail
cd "$(dirname "$0")"
SDK=${ANDROID_HOME:-$HOME/Library/Android/sdk}; [ -d "$SDK" ] || SDK=$HOME/Android/Sdk
BT=$(ls -d "$SDK"/build-tools/* | sort -V | tail -1); JAR=$(ls -d "$SDK"/platforms/android-*/android.jar | sort -V | tail -1)
rm -rf build && mkdir -p build/classes build/dex
"$BT/aapt2" link -o build/base.apk -I "$JAR" --manifest AndroidManifest.xml --min-sdk-version 25 --target-sdk-version 25 --version-code 2 --version-name 2
javac --release 8 -Xlint:-options -cp "$JAR" -d build/classes $(find src -name '*.java')
"$BT/d8" --min-api 25 --lib "$JAR" --output build/dex $(find build/classes -name '*.class')
(cd build/dex && zip -q -u ../base.apk classes.dex)
"$BT/zipalign" -f -p 4 build/base.apk build/aligned.apk
# Ta clé : garde-la, sans elle il faudra désinstaller l'appli avant de la mettre à jour.
[ -f key.keystore ] || keytool -genkeypair -keystore key.keystore -storepass android -keypass android -alias oreille -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Oreille" >/dev/null 2>&1
"$BT/apksigner" sign --ks key.keystore --ks-pass pass:android --out build/oreille.apk build/aligned.apk
"$BT/apksigner" verify build/oreille.apk && ls -l build/oreille.apk
