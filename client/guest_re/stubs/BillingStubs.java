// Compile-time stand-ins for the game's own billing classes.  They are only on
// the javac classpath and never packaged: at runtime the game's classes are used.
package jp.colopl.libs.billing;

import java.util.List;

interface BillingResultListener {
    void onCheckedPending(boolean found, boolean success);
    void onConsumeFinished(String token, String sku, int result);
    void onFinished();
    void onInventoryChecked(List purchases, int a, int b, boolean c, String d, String e, boolean f);
    void onProductDataReceived(List products, int result);
    void onPurchasesUpdated(List purchases, int kind, int result);
    void onSetupError(int code);
    void onSetupFinished();
}
