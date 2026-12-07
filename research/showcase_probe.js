// Gacha cabinet showcase probe (private preservation diagnostics).
//
// Hooks GachaTopShowcaseController's native il2cpp methods and logs the
// recommend chain: which reward is shown, which video is loaded, whether the
// async character creation branch actually runs, and where a chain stalls.
//
// Loaded by research/showcase_probe.py via frida.get_usb_device().attach(pid).
// All offsets are RVAs inside libil2cpp.so from the skeleton dump in
// dump/cs/DiffableCs/client/App/Client/GachaTopShowcaseController.cs.

var MODULE = 'libil2cpp.so';

var RVA = {
  changeRecommend: 0x863B378,
  setup: 0x863B250,
  setupRecommend: 0x8639F04,
  setupRecommendMoveNext: 0x8646934,
  setupRecommendVideoBranch: 0x863F33C,   // <SetupRecommend>b__0>d (Awaiter<VideoClip>)
  setupRecommendCharaBranch: 0x863EDA4,   // <SetupRecommend>b__1>d (Awaiter<ICharacterModel>)
  loadVideo: 0x8639618,
  loadVideoMoveNext: 0x86456DC,
  loadExtraSkillVideo: 0x8639708,
  playVideo: 0x86397F8,
  createCharacter: 0x86390DC,
  createCharacterMoveNext: 0x86432B8,
  getCurrentRecommend: 0x863AD88,
  getRecommendCount: 0x863ADD4,
  linkedNodeValueGetter: 0xBE782F4,       // System.Collections.Generic.LinkedListNode<T>.get_Value
};

function log(msg) {
  send({ kind: 'log', msg: '' + msg });
}

// ---------------------------------------------------------------------------
// il2cpp object helpers
// ---------------------------------------------------------------------------
// C# string layout: [0x00 klass][0x08 monitor][0x10 int length][0x14 UTF-16]
function readCsString(p) {
  try {
    if (p.isNull()) return null;
    var len = p.add(0x10).readS32();
    if (len < 0 || len > 1024) return '<bad-len:' + len + '>';
    return p.add(0x14).readUtf16String(len);
  } catch (e) {
    return '<err:' + e + '>';
  }
}

// Decode the field offset used by a 12-byte shared-generic getter:
//   ldr x0, [x0, #imm]  ; ret
function decodeLdrOffset(rva, fallback) {
  try {
    var insn = ptr(rva).readU32();
    if ((insn & 0xFFC00000) === 0xF9400000) {
      var imm = (insn >>> 10) & 0xFFF;
      return imm * 8;
    }
  } catch (e) { }
  return fallback;
}

var nodeItemOffset = null;

function nodeValue(node) {
  try {
    if (node.isNull()) return null;
    if (nodeItemOffset !== null) return node.add(nodeItemOffset).readPointer();
    var f = new NativeFunction(base.add(RVA.linkedNodeValueGetter), 'pointer', ['pointer']);
    return f(node);
  } catch (e) {
    return null;
  }
}

// GachaRecommendedReward (dump/cs/DiffableCs/net/Game/Net/GachaRecommendedReward.cs)
//   0x10 Chara, 0x18 CharaSkin, 0x20 CharaSkinColor, 0x28 CharaAccessory,
//   0x30 Badge, 0x38 ExtraSkill, 0x40 int Rarity, 0x48 Reward, 0x50 string Description
function rewardSummary(r) {
  try {
    if (!r || r.isNull()) return 'reward=null';
    var parts = [];
    var desc = readCsString(r.add(0x50).readPointer());
    parts.push('desc="' + (desc || '') + '"');
    parts.push('rarity=' + r.add(0x40).readS32());
    var names = ['chara', 'skin', 'skinColor', 'accessory', 'badge', 'extraSkill'];
    var offs = [0x10, 0x18, 0x20, 0x28, 0x30, 0x38];
    var present = [];
    for (var i = 0; i < offs.length; i++) {
      var v = r.add(offs[i]).readPointer();
      if (!v.isNull()) present.push(names[i]);
    }
    parts.push('present=[' + present.join(',') + ']');
    return parts.join(' ');
  } catch (e) {
    return 'reward=<err:' + e + '>';
  }
}

var base = null;
var currentFn = null;
var countFn = null;
var lastController = null;

function currentReward() {
  try {
    if (!lastController || lastController.isNull()) return null;
    return currentFn(lastController);
  } catch (e) {
    return null;
  }
}

function recommendCount() {
  try {
    if (!lastController || lastController.isNull()) return -1;
    return countFn(lastController);
  } catch (e) {
    return -1;
  }
}

function logCurrent(tag) {
  try {
    log(tag + ' count=' + recommendCount() + ' ' + rewardSummary(currentReward()));
  } catch (e) {
    log(tag + ' <err:' + e + '>');
  }
}

// Per-state-machine de-duplication so each await resume is logged once.
var lastState = {};

function logState(tag, machine) {
  try {
    if (machine.isNull()) return;
    var st = machine.readS32();
    var key = tag + ':' + machine.toString();
    if (lastState[key] === st) return;
    lastState[key] = st;
    var extra = '';
    try {
      // <>4__this is the 2nd pointer field of every state machine here.
      var self = machine.add(0x18).readPointer();
      extra = ' self=' + self;
    } catch (e) { }
    log(tag + ' state=' + st + extra);
  } catch (e) {
    log(tag + ' <state err:' + e + '>');
  }
}

// ---------------------------------------------------------------------------
// Install
// ---------------------------------------------------------------------------
try {
  var mod = Process.findModuleByName(MODULE);
  if (!mod) {
    log('module ' + MODULE + ' not found');
    throw new Error('no module');
  }
  base = mod.base;
  nodeItemOffset = decodeLdrOffset(base.add(RVA.linkedNodeValueGetter), null);
  currentFn = new NativeFunction(base.add(RVA.getCurrentRecommend), 'pointer', ['pointer']);
  countFn = new NativeFunction(base.add(RVA.getRecommendCount), 'int', ['pointer']);
  log('installed at ' + base + ' nodeItemOffset=' +
      (nodeItemOffset === null ? 'fallback' : '0x' + nodeItemOffset.toString(16)));

  function hook(rva, name, onEnter) {
    try {
      Interceptor.attach(base.add(rva), { onEnter: onEnter });
      log('hook ' + name + ' ok');
    } catch (e) {
      log('hook ' + name + ' FAILED: ' + e);
    }
  }

  hook(RVA.setup, 'Setup', function (args) {
    lastController = args[0];
    log('SETUP controller=' + args[0]);
  });

  hook(RVA.changeRecommend, 'ChangeRecommend', function (args) {
    log('CHANGE-RECOMMEND enter');
    setImmediate && setImmediate(function () {
      logCurrent('CHANGE-RECOMMEND after');
    });
  });

  hook(RVA.setupRecommend, 'SetupRecommend', function (args) {
    var node = args[1];
    log('SETUP-RECOMMEND enter node=' + node + ' value=' + rewardSummary(nodeValue(node)));
  });

  hook(RVA.setupRecommendMoveNext, 'SetupRecommendMoveNext', function (args) {
    logState('SETUP-RECOMMEND-MN', args[0]);
  });

  hook(RVA.setupRecommendVideoBranch, 'SetupRecommendVideoBranch', function (args) {
    logState('VIDEO-BRANCH-MN', args[0]);
  });

  hook(RVA.setupRecommendCharaBranch, 'SetupRecommendCharaBranch', function (args) {
    logState('CHARA-BRANCH-MN', args[0]);
  });

  hook(RVA.loadVideo, 'LoadVideo', function (args) {
    log('LOAD-VIDEO enter this=' + args[0] + ' skinId=' + args[1].toInt32());
  });

  hook(RVA.loadVideoMoveNext, 'LoadVideoMoveNext', function (args) {
    logState('LOAD-VIDEO-MN', args[0]);
  });

  hook(RVA.loadExtraSkillVideo, 'LoadExtraSkillVideo', function (args) {
    log('LOAD-EXTRASKILL-VIDEO enter id=' + args[1].toInt32());
  });

  hook(RVA.playVideo, 'PlayVideo', function (args) {
    var clip = args[1];
    log('PLAY-VIDEO enter clip=' + (clip.isNull() ? 'null' : clip));
  });

  // CharacterModelSetupParam: 0x10 charaId, 0x14 skinId, 0x18 skinColorId
  hook(RVA.createCharacter, 'CreateCharacter', function (args) {
    var p = args[1];
    var ids = '?';
    try {
      ids = 'charaId=' + p.add(0x10).readS32() +
            ' skinId=' + p.add(0x14).readS32() +
            ' colorId=' + p.add(0x18).readS32();
    } catch (e) { ids = '<err:' + e + '>'; }
    log('CREATE-CHARACTER enter ' + ids + ' hideWeapon=' + (args[2].toInt32() & 0xff));
  });

  hook(RVA.createCharacterMoveNext, 'CreateCharacterMoveNext', function (args) {
    logState('CREATE-CHARACTER-MN', args[0]);
  });

  log('probe ready');
} catch (e) {
  log('probe install failed: ' + e);
}

rpc.exports = {
  snap: function () {
    return {
      count: recommendCount(),
      current: rewardSummary(currentReward()),
      controller: lastController ? lastController.toString() : null,
    };
  },
};
