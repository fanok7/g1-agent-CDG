package com.iinterim.g1link;

import android.accessibilityservice.AccessibilityService;
import android.bluetooth.BluetoothAdapter;
import android.content.Intent;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.Log;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.net.Inet4Address;
import java.util.List;

/**
 * Garde la tablette reliée au robot G1 par Bluetooth (profil PAN « Accès Internet »).
 *
 * Android ne relance jamais seul ce profil quand le lien tombe (redémarrage du robot ou de
 * la tablette), et une appli normale n'a pas le droit de le relancer par l'API
 * (BluetoothPan.connect exige BLUETOOTH_PRIVILEGED). Ce service d'accessibilité refait donc
 * le geste humain, puis rend la main à Fully Kiosk :
 *
 *   pas d'adresse 192.168.50.x sur bt-pan depuis 20 s
 *     → Paramètres → Bluetooth → toucher « G1-Robot »
 *        - G1-Robot était déconnecté : le toucher lance la connexion → on attend l'adresse ;
 *        - G1-Robot était connecté sans adresse (DHCP abandonné par Android) : le toucher
 *          ouvre sa fiche → « Accès Internet » coupé puis remis → on attend l'adresse.
 *
 * Journal : adb logcat -s G1Link
 */
public class G1LinkService extends AccessibilityService {
    private static final String TAG = "G1Link";
    private static final String DEVICE = "G1-Robot";
    private static final String IFACE = "bt-pan";
    private static final String SUBNET = "192.168.50.";
    private static final String KIOSK = "de.ozerov.fully";
    private static final String SETTINGS = "com.android.settings";
    private static final String INTERNET = "Internet"; // « Accès Internet » / « Internet access »

    private static final long TICK_IDLE_MS = 5_000;
    private static final long TICK_ACTIVE_MS = 700;
    private static final long NO_IP_GRACE_MS = 20_000;  // laisse finir un DHCP en cours
    private static final long BACKOFF_MIN_MS = 15_000;
    private static final long BACKOFF_MAX_MS = 120_000;
    private static final long FIND_TIMEOUT_MS = 10_000;
    private static final long DETAILS_WAIT_MS = 3_000;  // le temps que la fiche s'ouvre (ou pas)
    private static final long WAIT_IP_TIMEOUT_MS = 30_000;
    private static final long TOGGLE_PAUSE_MS = 3_000;
    private static final long CLICK_GAP_MS = 2_000;

    private enum Phase { IDLE, TAP_DEVICE, AFTER_TAP, RESET_OFF, RESET_ON, WAIT_IP }

    private final Handler handler = new Handler(Looper.getMainLooper());
    private Phase phase = Phase.IDLE;
    private long phaseStart, nextAttempt, noIpSince, lastClick;
    private long backoff = BACKOFF_MIN_MS;
    private String foregroundPkg = "";

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            try {
                step();
            } catch (Exception e) {
                Log.e(TAG, "erreur", e);
                end(false);
            }
            handler.postDelayed(this, phase == Phase.IDLE ? TICK_IDLE_MS : TICK_ACTIVE_MS);
        }
    };

    @Override protected void onServiceConnected() {
        Log.i(TAG, "service démarré, lien " + (hasIp() ? "OK" : "absent"));
        handler.removeCallbacks(tick);
        handler.post(tick);
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent e) {
        if (e.getEventType() == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED && e.getPackageName() != null) {
            foregroundPkg = e.getPackageName().toString();
        }
    }

    @Override public void onInterrupt() { }

    @Override public void onDestroy() {
        handler.removeCallbacks(tick);
        super.onDestroy();
    }

    private void step() {
        long now = SystemClock.elapsedRealtime();
        if (hasIp()) {
            noIpSince = 0;
            if (phase != Phase.IDLE) {
                Log.i(TAG, "liaison rétablie");
                end(true);
            }
            backoff = BACKOFF_MIN_MS;
            return;
        }
        if (noIpSince == 0) noIpSince = now;

        if (phase == Phase.IDLE) {
            if (now < nextAttempt || now - noIpSince < NO_IP_GRACE_MS || !screenOn()) return;
            // Quelqu'un est dans les Paramètres (maintenance) : on ne lui prend pas la main.
            if (SETTINGS.equals(foregroundPkg)) return;
            // Android 13 interdit aux applis de rallumer le Bluetooth elles-mêmes : on attend.
            if (!bluetoothOn()) {
                Log.w(TAG, "Bluetooth éteint sur la tablette : en attente");
                nextAttempt = now + BACKOFF_MAX_MS;
                return;
            }
            Log.i(TAG, "pas de liaison depuis " + (now - noIpSince) / 1000 + " s : reconnexion");
            Intent i = new Intent(Settings.ACTION_BLUETOOTH_SETTINGS);
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
            startActivity(i);
            lastClick = now; // laisse l'écran s'afficher avant le premier toucher
            setPhase(Phase.TAP_DEVICE, now);
            return;
        }

        long inPhase = now - phaseStart;
        AccessibilityNodeInfo root = getRootInActiveWindow();
        boolean inSettings = root != null && root.getPackageName() != null
                && SETTINGS.equals(root.getPackageName().toString());

        switch (phase) {
            case TAP_DEVICE:
                if (inSettings && click(findRow(root, DEVICE, false), now)) {
                    Log.i(TAG, "G1-Robot touché");
                    setPhase(Phase.AFTER_TAP, now);
                } else if (inPhase > FIND_TIMEOUT_MS) {
                    Log.w(TAG, "G1-Robot introuvable à l'écran");
                    end(false);
                }
                break;
            case AFTER_TAP:
                if (inSettings && findRow(root, INTERNET, true) != null) {
                    Log.i(TAG, "fiche ouverte (connecté sans adresse) : relance d'Accès Internet");
                    setPhase(Phase.RESET_OFF, now);
                } else if (inPhase > DETAILS_WAIT_MS) {
                    setPhase(Phase.WAIT_IP, now); // connexion en cours
                }
                break;
            case RESET_OFF:
                if (inSettings && click(findRow(root, INTERNET, true), now)) {
                    Log.i(TAG, "Accès Internet coupé");
                    setPhase(Phase.RESET_ON, now);
                } else if (inPhase > FIND_TIMEOUT_MS) {
                    end(false);
                }
                break;
            case RESET_ON:
                if (inPhase < TOGGLE_PAUSE_MS) break;
                if (inSettings && click(findRow(root, INTERNET, true), now)) {
                    Log.i(TAG, "Accès Internet remis");
                    setPhase(Phase.WAIT_IP, now);
                } else if (inPhase > FIND_TIMEOUT_MS) {
                    end(false);
                }
                break;
            case WAIT_IP:
                if (inPhase > WAIT_IP_TIMEOUT_MS) {
                    Log.w(TAG, "pas d'adresse après la tentative (robot éteint ou hors de portée ?)");
                    end(false);
                }
                break;
            default:
                break;
        }
    }

    private void setPhase(Phase p, long now) {
        phase = p;
        phaseStart = now;
    }

    private void end(boolean success) {
        long now = SystemClock.elapsedRealtime();
        boolean wasActive = phase != Phase.IDLE;
        phase = Phase.IDLE;
        if (success) {
            backoff = BACKOFF_MIN_MS;
            nextAttempt = 0;
        } else {
            nextAttempt = now + backoff;
            Log.i(TAG, "nouvel essai dans " + backoff / 1000 + " s");
            backoff = Math.min(backoff * 2, BACKOFF_MAX_MS);
        }
        if (wasActive) backToKiosk();
    }

    private void backToKiosk() {
        Intent i = getPackageManager().getLaunchIntentForPackage(KIOSK);
        if (i == null) {
            performGlobalAction(GLOBAL_ACTION_HOME);
            return;
        }
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
        startActivity(i);
    }

    /** Ligne cliquable qui contient le texte ; withSwitch = la ligne doit porter un interrupteur. */
    private static AccessibilityNodeInfo findRow(AccessibilityNodeInfo root, String text, boolean withSwitch) {
        if (root == null) return null;
        List<AccessibilityNodeInfo> hits = root.findAccessibilityNodeInfosByText(text);
        for (AccessibilityNodeInfo n : hits) {
            AccessibilityNodeInfo row = n;
            while (row != null && !row.isClickable()) row = row.getParent();
            if (row == null) continue;
            if (!withSwitch || containsSwitch(row)) return row;
        }
        return null;
    }

    private static boolean containsSwitch(AccessibilityNodeInfo n) {
        if (n == null) return false;
        CharSequence cls = n.getClassName();
        if (cls != null && cls.toString().endsWith("Switch")) return true;
        for (int k = 0; k < n.getChildCount(); k++) {
            if (containsSwitch(n.getChild(k))) return true;
        }
        return false;
    }

    private boolean click(AccessibilityNodeInfo row, long now) {
        if (row == null || now - lastClick < CLICK_GAP_MS) return false;
        lastClick = now;
        return row.performAction(AccessibilityNodeInfo.ACTION_CLICK);
    }

    private boolean screenOn() {
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        return pm == null || pm.isInteractive();
    }

    private static boolean bluetoothOn() {
        try {
            BluetoothAdapter bt = BluetoothAdapter.getDefaultAdapter();
            return bt == null || bt.isEnabled();
        } catch (SecurityException se) {
            return true;
        }
    }

    /** Vrai si un réseau Android sur bt-pan porte une adresse 192.168.50.x. */
    private boolean hasIp() {
        ConnectivityManager cm = (ConnectivityManager) getSystemService(CONNECTIVITY_SERVICE);
        if (cm == null) return false;
        for (Network n : cm.getAllNetworks()) {
            LinkProperties lp = cm.getLinkProperties(n);
            if (lp == null || !IFACE.equals(lp.getInterfaceName())) continue;
            for (LinkAddress la : lp.getLinkAddresses()) {
                if (la.getAddress() instanceof Inet4Address
                        && la.getAddress().getHostAddress().startsWith(SUBNET)) return true;
            }
        }
        return false;
    }
}
