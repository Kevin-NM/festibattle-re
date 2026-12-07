// Trace InGameUIController UI open/close calls with timestamps and LRs.
var mod = Process.findModuleByName('libil2cpp.so');
if (mod === null) { console.log('libil2cpp.so NOT FOUND'); }
else {
    var base = mod.base;
    var t0 = Date.now();
    function off(x) { return '0x' + x.sub(base).toString(16); }
    var targets = [
        [0x89CA8BC, 'OpenCockpit'],
        [0x89CB130, 'OpenCockpitForMatching'],
        [0x89CB23C, 'CloseCockpitForMatching'],
        [0x89CAC48, '_OpenInGamePlayerUI'],
        [0x89CBD08, '_CloseInGamePlayerUI'],
        [0x89CA8F8, '_OpenInGameCommonUI'],
        [0x89CB26C, '_CloseInGameCommonUI'],
        [0x89D1230, 'Show'],
        [0x89D1258, 'Hide'],
        [0x89CB548, 'close_89cb548'],
        [0x89CB60C, 'close_89cb60c'],
        [0x89CAD9C, 'fn_89cad9c'],
        [0x89CAE58, 'fn_89cae58']
    ];
    var ui = null;
    targets.forEach(function (t) {
        try {
            Interceptor.attach(base.add(t[0]), {
                onEnter: function (args) {
                    var self = args[0];
                    if (!ui && !self.isNull()) ui = self;
                    var lr = this.context.lr;
                    console.log('t=' + ((Date.now() - t0) / 1000).toFixed(2) + ' CALL ' + t[1] + ' x0=' + self + ' lr=' + off(lr));
                }
            });
        } catch (e) { console.log('hook FAIL ' + t[1] + ': ' + e); }
    });
    // Request handler for actions executed on the game's main thread via Update.
    var pending = [];
    Interceptor.attach(base.add(0x89CFB58), {
        onEnter: function (args) {
            if (!ui && !args[0].isNull()) ui = args[0];
            if (pending.length) {
                var action = pending.shift();
                try {
                    var rva = action[0], label = action[1];
                    console.log('t=' + ((Date.now() - t0) / 1000).toFixed(2) + ' EXEC ' + label + ' on ' + args[0]);
                    var fn = new NativeFunction(base.add(rva), 'void', ['pointer']);
                    fn(args[0]);
                    console.log('t=' + ((Date.now() - t0) / 1000).toFixed(2) + ' DONE ' + label);
                } catch (e) { console.log('EXEC ERR ' + e); }
            }
        }
    });
    rpc.exports = {
        state: function () {
            if (!ui) return {ui: null};
            return {ui: ui.toString(), f1c0: ui.add(0x1c0).readU8(), f208: ui.add(0x208).readU8()};
        },
        open_cockpit: function () { pending.push([0x89CA8BC, 'OpenCockpit']); return 'queued'; },
        open_matching: function () { pending.push([0x89CB130, 'OpenCockpitForMatching']); return 'queued'; },
        open_player: function () { pending.push([0x89CAC48, 'OpenPlayerUI']); return 'queued'; }
    };
    console.log('HOOKS_READY base=' + base);
}
