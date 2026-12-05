const fs = require('node:fs');
const path = require('node:path');
const { withAppBuildGradle, withDangerousMod, withMainApplication, withProjectBuildGradle } = require('expo/config-plugins');

function shortenWindowsCmakePaths(config) {
  return withAppBuildGradle(config, context => {
    if (context.modResults.language !== 'groovy') throw new Error('Expected Groovy app Gradle file.');
    const tag = '// A32.2 Windows CMake staging';
    if (!context.modResults.contents.includes(tag)) context.modResults.contents += `
${tag}
if (System.getProperty('os.name').toLowerCase(java.util.Locale.ROOT).contains('windows')) {
    android.externalNativeBuild.cmake.buildStagingDirectory = new File(System.getProperty('user.home'), '.ak-cxx')
    android.defaultConfig.externalNativeBuild.cmake.arguments '-DCMAKE_OBJECT_PATH_MAX=248'
}
`;
    return context;
  });
}

function supportGradle9(config) {
  return withDangerousMod(config, ['android', context => {
    const packageFile = require.resolve('onnxruntime-react-native/package.json', { paths: [context.modRequest.projectRoot] });
    const packageVersion = JSON.parse(fs.readFileSync(packageFile, 'utf8')).version;
    if (packageVersion !== '1.24.3') throw new Error('Review the Gradle compatibility patch for the new ORT version.');
    const buildFile = path.join(path.dirname(packageFile), 'android', 'build.gradle');
    const source = fs.readFileSync(buildFile, 'utf8');
    // Gradle 9 removed org.gradle.util.VersionNumber. The bridge already parses the RN minor version.
    const old = 'VersionNumber.parse(REACT_NATIVE_VERSION) < VersionNumber.parse("0.71")';
    const replacement = 'REACT_NATIVE_VERSION.startsWith("0.") && REACT_NATIVE_MINOR_VERSION < 71';
    if (source.includes(old)) fs.writeFileSync(buildFile, source.replace(old, replacement));
    else if (!source.includes(replacement)) throw new Error('Unexpected ONNX Runtime Gradle prerequisite expression.');
    return context;
  }]);
}

function pinRuntime(config) {
  return withProjectBuildGradle(config, context => {
    if (context.modResults.language !== 'groovy') throw new Error('Expected Groovy Gradle project.');
    const tag = '// A32.2 pinned ONNX Runtime';
    if (!context.modResults.contents.includes(tag)) context.modResults.contents += `
${tag}
subprojects {
  configurations.configureEach {
    resolutionStrategy.force 'com.microsoft.onnxruntime:onnxruntime-android:1.24.3'
  }
}
`;
    return context;
  });
}

module.exports = config => withMainApplication(shortenWindowsCmakePaths(pinRuntime(supportGradle9(config))), context => {
  // The installed package has a legacy unimodule.json: Expo links its Gradle project
  // but omits the ReactPackage from the generated React Native package list.
  const tag = '// A32.2 register ORT ReactPackage';
  const application = context.modResults;
  if (!application.contents.includes(tag)) {
    const hook = 'PackageList(this).packages.apply {';
    if (application.language !== 'kt' || !application.contents.includes(hook)) {
      throw new Error('Cannot register the ONNX Runtime package in the Expo Kotlin template.');
    }
    const pkg = 'ai.onnxruntime.reactnative.OnnxruntimePackage';
    application.contents = application.contents.replace(hook, match =>
      `${match}\n              ${tag}\n              if (none { it is ${pkg} }) add(${pkg}())`);
  }
  return context;
});
