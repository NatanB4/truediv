function getAppName(manifest) {
  // Electron Builder omits build from the packaged manifest.
  const build = Object.hasOwn(manifest, 'build') ? manifest.build : undefined;
  return build?.productName || 'TrueDiv';
}

module.exports = { getAppName };
