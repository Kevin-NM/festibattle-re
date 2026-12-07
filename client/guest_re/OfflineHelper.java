package jp.colopl.libs.billing;

import android.app.Activity;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import java.lang.reflect.Constructor;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Guest stand-in for the game's BillingHelper.
 *
 * Google Play billing cannot work in the re-signed Guest package, and the Frida
 * hook used on Main cannot attach to it.  The build points the game's
 * "billing.BillingHelper" literal at this class, which keeps the same static API
 * and behaves like client/billing_hook.js: products and purchases are
 * synthesized locally, the C# side then posts the receipt to the local server's
 * /api/payments/android-deposit, and the server credits the device's own save.
 * Setup, the pending check and the inventory check answer with the values the
 * game's BillingController sends when Play reports success and nothing pending.
 * The real controller is never started: on Guest, Play setup fails, and its
 * checks wait for a connection that never comes, which leaves the game behind
 * an invisible blocker.
 */
public final class OfflineHelper {
    private static final String TAG = "FESTIBH";
    private static final Map<String, Object[]> SHOP = new HashMap<>();
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static volatile BillingResultListener listener;

    static {
        product("jp.colopl.gvg.jewel_140_special_v1", 980, "フェスバ+ウェルカムパック");
        product("jp.colopl.gvg.jewel_a_v1", 350, "ジュエルパックA");
        product("jp.colopl.gvg.jewel_b_v1", 980, "ジュエルパックB");
        product("jp.colopl.gvg.jewel_c_v1", 2100, "ジュエルパックC");
        product("jp.colopl.gvg.jewel_d_v1", 3500, "ジュエルパックD");
        product("jp.colopl.gvg.jewel_g_v1", 4900, "ジュエルパックG");
        product("jp.colopl.gvg.jewel_e_v1", 5600, "ジュエルパックE");
        product("jp.colopl.gvg.jewel_f_v1", 9800, "ジュエルパックF");
    }

    private OfflineHelper() {
    }

    private static void product(String id, int price, String name) {
        SHOP.put(id, new Object[] {price, name});
    }

    private static String name(String id) {
        Object[] info = SHOP.get(id);
        return info == null ? id : (String) info[1];
    }

    private static Object details(String id) {
        try {
            Object[] info = SHOP.get(id);
            int price = info == null ? 0 : (Integer) info[0];
            JSONObject offer = new JSONObject()
                    .put("priceAmountMicros", price * 1000000L)
                    .put("priceCurrencyCode", "JPY")
                    .put("formattedPrice", "¥" + price);
            String json = new JSONObject()
                    .put("productId", id)
                    .put("type", "inapp")
                    .put("title", name(id))
                    .put("name", name(id))
                    .put("description", name(id))
                    .put("skuDetailsToken", "local-token")
                    .put("oneTimePurchaseOfferDetails", offer)
                    .toString();
            Constructor<?> make = Class.forName("com.android.billingclient.api.ProductDetails")
                    .getDeclaredConstructor(String.class);
            make.setAccessible(true);
            return make.newInstance(json);
        } catch (Exception e) {
            Log.w(TAG, "[guest] ProductDetails failed " + id, e);
            return null;
        }
    }

    private static List<Object> details(List<?> ids) {
        List<Object> out = new ArrayList<>();
        if (ids == null) {
            return out;
        }
        for (Object raw : ids) {
            String id = String.valueOf(raw);
            Object made = details(id);
            if (made != null) {
                out.add(made);
            }
        }
        return out;
    }

    public static void Init(Activity activity, BillingResultListener result) {
        listener = result;
        Log.i(TAG, "[guest] offline billing installed");
        later("Init", () -> listener.onSetupFinished());
    }

    public static boolean IsServiceConnected() {
        return true;
    }

    /** Like Play's callback, answer after the caller has started waiting. */
    private static void later(String what, Runnable answer) {
        MAIN.post(() -> {
            if (listener == null) {
                Log.w(TAG, "[guest] " + what + " before Init");
                return;
            }
            answer.run();
            Log.i(TAG, "[guest] " + what + " answered");
        });
    }

    public static void CheckPending() {
        // BillingController's pending callback, then finishBillingRunning: the C#
        // side ignores the pending result and waits for onFinished.
        later("CheckPending", () -> {
            listener.onCheckedPending(false, true);
            listener.onFinished();
        });
    }

    public static void CheckInventory(boolean flag, String productId, String userId, boolean subs,
                                      boolean offer) {
        // BillingController.processCheckInventoryResult with an empty list.
        later("CheckInventory flag=" + flag, () -> {
            if (flag) {
                listener.onInventoryChecked(new ArrayList<>(), 0, 0, true, "", "", offer);
            } else {
                listener.onInventoryChecked(new ArrayList<>(), 3, 0, false, productId, userId, offer);
            }
        });
    }

    public static String GetProductNameById(String id) {
        return name(id);
    }

    public static String GetPurchaseType() {
        return "google";
    }

    public static void QueryProductDetails(List<?> ids, boolean force) {
        List<Object> out = details(ids);
        Log.i(TAG, "[guest] QueryProductDetails -> " + out.size());
        BillingResultListener result = listener;
        if (result != null) {
            result.onProductDataReceived(out, 0);
        }
    }

    public static void StartBilling(String productId, String userId, boolean isOffer) {
        BillingResultListener result = listener;
        if (result == null) {
            Log.w(TAG, "[guest] StartBilling before Init");
            return;
        }
        try {
            long now = System.currentTimeMillis();
            String json = new JSONObject()
                    .put("orderId", "GPA.LOCAL." + now)
                    .put("packageName", "jp.colopl.gvg")
                    .put("productId", productId)
                    .put("productIds", new JSONArray().put(productId))
                    .put("purchaseTime", now)
                    .put("purchaseToken", "local-" + productId + "-" + now)
                    .put("purchaseState", 0)
                    .put("acknowledged", false)
                    .put("quantity", 1)
                    .put("autoRenewing", false)
                    .put("developerPayload", "")
                    .toString();
            Object purchase = Class.forName("com.android.billingclient.api.Purchase")
                    .getConstructor(String.class, String.class)
                    .newInstance(json, "local-signature");
            List<Object> purchases = new ArrayList<>();
            purchases.add(purchase);
            Log.i(TAG, "[guest] StartBilling " + productId + " -> local purchase");
            result.onPurchasesUpdated(purchases, 1, 0);
        } catch (Exception e) {
            Log.w(TAG, "[guest] StartBilling failed " + productId, e);
        }
    }

    public static void ConsumePurchase(String token, String sku) {
        BillingResultListener result = listener;
        if (result != null) {
            result.onConsumeFinished(token, sku, 0);
            result.onFinished();
        }
        Log.i(TAG, "[guest] ConsumePurchase " + sku);
    }

    // The real controller is never started, so there is nothing to stop or reset.
    public static void destroy() {
    }

    public static void resetRunning() {
    }
}
