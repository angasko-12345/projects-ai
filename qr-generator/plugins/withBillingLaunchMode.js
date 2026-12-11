const { withAndroidManifest } = require('@expo/config-plugins');

/**
 * Purchase flows can hand off to a banking app for payment verification.
 * RevenueCat requires the purchase-triggering activity to use launchMode
 * `standard` or `singleTop`: with the Expo/RN default `singleTask`, backgrounding
 * the app for that hand-off can cancel the purchase. Applied at prebuild time
 * so android/ stays generated and is never edited by hand.
 *
 * This plugin throws instead of silently skipping when the expected manifest
 * shape is missing: a prebuild layout change must not remove the launch mode
 * without anyone noticing.
 */
module.exports = function withBillingLaunchMode(config) {
  return withAndroidManifest(config, (modConfig) => {
    const application = modConfig.modResults.manifest.application?.[0];
    if (!application) {
      throw new Error(
        'withBillingLaunchMode: no <application> element found in AndroidManifest.xml.',
      );
    }
    const mainActivity = application.activity?.find(
      (activity) => activity.$?.['android:name'] === '.MainActivity',
    );
    if (!mainActivity) {
      throw new Error(
        'withBillingLaunchMode: MainActivity (.MainActivity) not found in AndroidManifest.xml. ' +
          'RevenueCat needs android:launchMode="singleTop" on the purchase-triggering activity; ' +
          'update this plugin to match the new prebuild layout.',
      );
    }
    mainActivity.$['android:launchMode'] = 'singleTop';
    return modConfig;
  });
};
