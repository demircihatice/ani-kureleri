const { withAndroidManifest } = require('expo/config-plugins');

function withSpherePermissions(config) {
  return withAndroidManifest(config, mod => {
    const permissions = mod.modResults.manifest['uses-permission'] ??= [];
    const names = [
      ['BLUETOOTH_SCAN', { 'android:usesPermissionFlags': 'neverForLocation' }],
      ['BLUETOOTH_CONNECT', {}],
      ['BLUETOOTH', { 'android:maxSdkVersion': '30' }],
      ['BLUETOOTH_ADMIN', { 'android:maxSdkVersion': '30' }],
      ['ACCESS_FINE_LOCATION', { 'android:maxSdkVersion': '30' }],
    ];
    for (const [name, attributes] of names) {
      const fullName = 'android.permission.' + name;
      if (!permissions.some(permission => permission.$['android:name'] === fullName)) {
        permissions.push({ $: { 'android:name': fullName, ...attributes } });
      }
    }
    return mod;
  });
}

module.exports = ({ config }) => {
  return {
    ...config,
    plugins: [...(config.plugins || []), 'onnxruntime-react-native', './plugins/withPinnedOrt', withSpherePermissions],
    android: {
      ...config.android,
      package: 'com.anikureleri.edgeaitest',
      allowBackup: false,
    },
  };
};
