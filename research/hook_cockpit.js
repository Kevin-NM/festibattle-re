// Log InGameUIController cockpit-related calls during matching warm-up.
// RVA == file offset in this build; runtime address = module base + RVA.
var mod = Process.findModuleByName('libil2cpp.so');
if (mod === null) {
    console.log('libil2cpp.so NOT FOUND');
} else {
    var base = mod.base;
    console.log('libil2cpp base=' + base);
    var targets = [
        [0x89CA8BC, 'OpenCockpit'],
        [0x89CB130, 'OpenCockpitForMatching'],
        [0x89D1230, 'IInGameUI.Show'],
        [0x89D1258, 'IInGameUI.Hide'],
        [0x89CAC48, '_OpenInGamePlayerUI'],
        [0x89CA8F8, '_OpenInGameCommonUI'],
        [0x89CBD08, '_CloseInGamePlayerUI'],
        [0x89CB1F8, '_CloseMachRuleUI']
    ];
    targets.forEach(function (t) {
        var rva = t[0], name = t[1];
        try {
            Interceptor.attach(base.add(rva), {
                onEnter: function (args) {
                    var lr = this.context.lr;
                    var off = '';
                    try {
                        var m = Process.findModuleByAddress(lr);
                        if (m !== null) off = m.name + '+0x' + lr.sub(m.base).toString(16);
                    } catch (e) { off = '?'; }
                    console.log('CALL ' + name + ' x0=' + args[0] + ' lr=' + lr + ' (' + off + ')');
                }
            });
            console.log('hooked ' + name + ' @ ' + base.add(rva));
        } catch (e) {
            console.log('hook FAIL ' + name + ': ' + e);
        }
    });
    console.log('HOOKS_READY');
}
