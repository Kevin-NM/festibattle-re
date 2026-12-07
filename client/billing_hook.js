// Local Google Play billing bypass (private preservation PoC).
//
// Tap a jewel pack -> save slot is credited immediately, no Google Play,
// no game restart.
//
// Client chain: C# BillingService -> ColoplNative.NativeBillingAndroid ->
// jp.colopl.libs.billing.BillingHelper -> BillingController ->
// gpbl.BillingManager -> com.android.vending.
//
// Offline the Play client always errors (response code 2), so:
//   * product details are synthesized locally (otherwise BillingController
//     cannot find the ProductDetails and answers with
//     "課金処理 / 購入に失敗しました" before any billing call),
//   * StartBilling is replaced by a synthetic successful purchase, which makes
//     the C# side POST /api/payments/android-deposit to the mock server,
//   * ConsumePurchase must also fire onFinished(), otherwise BillingService's
//     BillingContext stays "in progress" and the shop stops accepting input.
//
// All logging goes to logcat tag FESTIBH (visible with `adb logcat -s FESTIBH`)
// so hook activity can be verified independently of the Frida session output.
Java.perform(function () {
  var Log = Java.use('android.util.Log');
  var Helper = Java.use('jp.colopl.libs.billing.BillingHelper');
  var Ctrl = Java.use('jp.colopl.libs.billing.BillingController');
  var Iface = Java.use('jp.colopl.libs.billing.BillingResultListener');
  var Purchase = Java.use('com.android.billingclient.api.Purchase');
  var ProductDetails = Java.use('com.android.billingclient.api.ProductDetails');
  var ArrayList = Java.use('java.util.ArrayList');

  function log(msg) {
    console.log(msg);
    try { Log.i('FESTIBH', msg); } catch (e) { }
  }

  // Prices from the archived shop list (data/capture/raw/0005_api_payments_list.json).
  var SHOP = {
    'jp.colopl.gvg.jewel_140_special_v1': { price: 980,  name: 'フェスバ+ウェルカムパック' },
    'jp.colopl.gvg.jewel_a_v1':           { price: 350,  name: 'ジュエルパックA' },
    'jp.colopl.gvg.jewel_b_v1':           { price: 980,  name: 'ジュエルパックB' },
    'jp.colopl.gvg.jewel_c_v1':           { price: 2100, name: 'ジュエルパックC' },
    'jp.colopl.gvg.jewel_d_v1':           { price: 3500, name: 'ジュエルパックD' },
    'jp.colopl.gvg.jewel_g_v1':           { price: 4900, name: 'ジュエルパックG' },
    'jp.colopl.gvg.jewel_e_v1':           { price: 5600, name: 'ジュエルパックE' },
    'jp.colopl.gvg.jewel_f_v1':           { price: 9800, name: 'ジュエルパックF' }
  };

  function productDetailsJson(id) {
    var info = SHOP[id] || { price: 0, name: id };
    return JSON.stringify({
      productId: id,
      type: 'inapp',
      title: info.name,
      name: info.name,
      description: info.name,
      skuDetailsToken: 'local-token',
      oneTimePurchaseOfferDetails: {
        priceAmountMicros: info.price * 1000000,
        priceCurrencyCode: 'JPY',
        formattedPrice: '¥' + info.price
      }
    });
  }

  function makeDetails(id) {
    try { return ProductDetails.$new(productDetailsJson(id)); }
    catch (e) { log('[hook] ProductDetails build failed ' + id + ': ' + e); return null; }
  }

  // mBillingResultListener is declared as the BillingResultListener interface;
  // the real object is a Unity AndroidJavaProxy ($ProxyNN).  Cast it so the
  // interface methods are callable from Frida.
  function listener() {
    try {
      var c = Helper.billingController.value;
      if (!c) return null;
      var raw = c.mBillingResultListener.value;
      if (!raw) return null;
      return Java.cast(raw, Iface);
    } catch (e) {
      log('listener() error: ' + e);
      return null;
    }
  }

  function cacheProduct(c, id) {
    try {
      var pd = makeDetails(id);
      if (pd && c.mProductInfo.value) c.mProductInfo.value.put(id, pd);
    } catch (e) { log('[hook] cacheProduct ' + id + ' failed: ' + e); }
  }

  log('[hook] installing; controller=' + Helper.billingController.value);

  Helper.IsServiceConnected.implementation = function () {
    log('[hook] IsServiceConnected -> true');
    return true;
  };

  // EXPERIMENTAL: synthesizing the pending/inventory checks deadlocks the
  // C# CheckIncompletedPurchase await and locks the whole UI.  Kept behind a
  // flag for further investigation; do not enable for normal play.
  var SYNTH_PENDING = false;

  // After a purchase the C# side re-checks pending transactions before the
  // next request.  Offline that check must resolve cleanly, otherwise the
  // next purchase aborts with "購入に失敗しました" before StartBilling.
  if (SYNTH_PENDING) Helper.CheckPending.implementation = function () {
    log('[hook] CheckPending -> no pending, success (deferred)');
    // The C# state machine subscribes its continuation only after this call
    // returns; a synchronous callback would be lost and the purchase would
    // hang silently.  Deliver the result on a later tick instead.
    setTimeout(function () {
      var l = listener();
      if (l) l.onCheckedPending(false, true);
      log('[hook] onCheckedPending(false,true) fired');
    }, 120);
  };

  // The C# purchase flow also re-checks for unconsumed inventory before a
  // request.  Offline the real check never completes, leaving the shop stuck
  // behind an invisible modal; answer it with "nothing pending, OK".
  if (SYNTH_PENDING) try {
    Helper.CheckInventory.overload('boolean', 'java.lang.String', 'java.lang.String', 'boolean', 'boolean').implementation = function (a1, a2, a3, a4, a5) {
      log('[hook] CheckInventory a1=' + a1 + ' a2=' + a2 + ' a3=' + a3 +
          ' a4=' + a4 + ' a5=' + a5 + ' (deferred OK/empty)');
      setTimeout(function () {
        var l = listener();
        if (!l) { log('[hook] no listener for onInventoryChecked'); return; }
        try {
          l.onInventoryChecked(ArrayList.$new(), 0, 0, !!a1, '' + (a2 || ''), '' + (a3 || ''), !!a4);
          log('[hook] onInventoryChecked(OK, empty) fired');
        } catch (e) { log('[hook] onInventoryChecked failed: ' + e); }
      }, 120);
    };
  } catch (e) { log('[hook] CheckInventory hook failed: ' + e); }

  // BillingController.startBilling looks the product up here; null means
  // "課金処理 / 購入に失敗しました" and no billing call is ever made.
  Ctrl.getProductDetails.implementation = function (productId) {
    var id = '' + productId;
    var pd = makeDetails(id);
    log('[hook] getProductDetails ' + id + ' -> synthetic=' + (pd !== null));
    // Do NOT call this.getProductDetails(): that re-enters this hook forever.
    return pd;
  };

  // Answer product queries locally: offline the real query fails with code 2.
  Ctrl.queryProductDetails.implementation = function (ids, force) {
    var c = this;
    var out = ArrayList.$new();
    var count = 0;
    try {
      var n = ids.size();
      for (var i = 0; i < n; i++) {
        var id = '' + ids.get(i);
        var pd = makeDetails(id);
        if (pd) { out.add(pd); cacheProduct(c, id); count++; }
      }
    } catch (e) { log('[hook] queryProductDetails arg error: ' + e); }
    log('[hook] queryProductDetails force=' + force + ' -> synthetic ' + count);
    var l = listener();
    if (l) l.onProductDataReceived(out, 0);
  };

  // Fallback for any caller that still goes through the static helper.
  Helper.QueryProductDetails.implementation = function (ids, force) {
    var out = ArrayList.$new();
    var count = 0;
    try {
      var n = ids.size();
      for (var i = 0; i < n; i++) {
        var id = '' + ids.get(i);
        var pd = makeDetails(id);
        if (pd) { out.add(pd); count++; }
      }
    } catch (e) { log('[hook] QueryProductDetails arg error: ' + e); }
    log('[hook] QueryProductDetails force=' + force + ' -> synthetic ' + count);
    var l = listener();
    if (l) l.onProductDataReceived(out, 0);
  };

  Helper.StartBilling.implementation = function (productId, userId, isOffer) {
    log('[hook] StartBilling productId=' + productId + ' user=' + userId +
        ' offer=' + isOffer);
    var l = listener();
    if (!l) { log('[hook] no BillingResultListener captured'); return; }
    var now = Date.now();
    var json = JSON.stringify({
      orderId: 'GPA.LOCAL.' + now,
      packageName: 'jp.colopl.gvg',
      productId: productId,
      productIds: [productId],
      purchaseTime: now,
      purchaseToken: 'local-' + productId + '-' + now,
      purchaseState: 0,
      acknowledged: false,
      quantity: 1,
      autoRenewing: false,
      developerPayload: ''
    });
    var p = Purchase.$new(json, 'local-signature');
    var list = ArrayList.$new();
    list.add(p);
    log('[hook] synthetic purchase -> onPurchasesUpdated(NewPurchase)');
    l.onPurchasesUpdated(list, 1, 0);
  };

  Helper.ConsumePurchase.implementation = function (token, sku) {
    log('[hook] ConsumePurchase sku=' + sku + ' token=' + token);
    var l = listener();
    if (!l) return;
    l.onConsumeFinished(token, sku, 0);
    l.onFinished();
    // Clear the controller's "billing running" guard so a following purchase
    // in the same shop session is not rejected before StartBilling.
    try { Helper.resetRunning(); } catch (e) { log('[hook] resetRunning failed: ' + e); }
    log('[hook] onConsumeFinished + onFinished fired');
  };

  log('[hook] installed');
});
