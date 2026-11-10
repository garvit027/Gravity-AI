package ai.gravity.mobile;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.text.InputType;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Locale;

/**
 * Thin, honest shell around the Gravity web app served by the user's own Mac.
 *
 * Everything (pairing, commands, activity, approvals, lid-closed controls) still
 * comes from the Mac. This activity only supplies two things a WebView cannot:
 * a server address store and the phone's native speech recognizer.
 */
public class MainActivity extends Activity {
    private static final int MIC_REQUEST = 41;

    private WebView web;
    private SpeechRecognizer recognizer;
    private boolean wantsMic = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        root.addView(web, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(root);

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);

        web.setWebViewClient(new WebViewClient());
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(() -> request.grant(request.getResources()));
            }
        });
        web.addJavascriptInterface(new MicBridge(), "AndroidMic");

        String url = prefs().getString("server_url", "");
        if (url == null || url.isEmpty()) {
            promptForServer();
        } else {
            web.loadUrl(url);
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences("gravity", MODE_PRIVATE);
    }

    private void promptForServer() {
        final EditText input = new EditText(this);
        input.setHint("http://192.168.1.20:8765/m");
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setText("http://");

        new AlertDialog.Builder(this)
                .setTitle("Gravity server")
                .setMessage("Open Phone in Gravity on your Mac and type the address it shows.")
                .setView(input)
                .setCancelable(false)
                .setPositiveButton("Connect", (dialog, which) -> {
                    String url = input.getText().toString().trim();
                    if (!url.startsWith("http://") && !url.startsWith("https://")) {
                        url = "http://" + url;
                    }
                    prefs().edit().putString("server_url", url).apply();
                    web.loadUrl(url);
                })
                .setNegativeButton("Quit", (dialog, which) -> finish())
                .show();
    }

    private void startVoice() {
        wantsMic = true;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, MIC_REQUEST);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            jsError("This phone has no speech recognizer installed. Type the command instead.");
            return;
        }
        if (recognizer != null) {
            recognizer.destroy();
        }
        recognizer = SpeechRecognizer.createSpeechRecognizer(this);
        recognizer.setRecognitionListener(new RecognitionListener() {
            @Override public void onReadyForSpeech(Bundle params) { }
            @Override public void onBeginningOfSpeech() { }
            @Override public void onRmsChanged(float rmsdB) { }
            @Override public void onBufferReceived(byte[] buffer) { }
            @Override public void onEndOfSpeech() { }
            @Override public void onEvent(int eventType, Bundle params) { }

            @Override
            public void onError(int error) {
                String message;
                switch (error) {
                    case SpeechRecognizer.ERROR_NO_MATCH:
                    case SpeechRecognizer.ERROR_SPEECH_TIMEOUT:
                        message = "I did not catch that. Hold the mic and try again.";
                        break;
                    case SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS:
                        message = "Microphone permission is needed for voice commands.";
                        break;
                    case SpeechRecognizer.ERROR_NETWORK:
                    case SpeechRecognizer.ERROR_NETWORK_TIMEOUT:
                        message = "The phone's speech service is offline. Type the command instead.";
                        break;
                    default:
                        message = "Voice input failed. Type the command instead.";
                        break;
                }
                jsError(message);
            }

            @Override
            public void onResults(Bundle results) {
                ArrayList<String> texts = results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                if (texts == null || texts.isEmpty()) {
                    jsError("I did not catch that. Hold the mic and try again.");
                    return;
                }
                jsResult(texts.get(0));
            }

            @Override
            public void onPartialResults(Bundle partialResults) { }
        });

        Intent intent = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        intent.putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag());
        intent.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        recognizer.startListening(intent);
    }

    private void stopVoice() {
        wantsMic = false;
        if (recognizer != null) {
            recognizer.stopListening();
            recognizer.destroy();
            recognizer = null;
        }
    }

    private void jsResult(String text) {
        evaluate("window.gravitySpeechResult && window.gravitySpeechResult(" + JSONObject.quote(text) + ")");
    }

    private void jsError(String message) {
        evaluate("window.gravitySpeechError && window.gravitySpeechError(" + JSONObject.quote(message) + ")");
    }

    private void evaluate(String script) {
        runOnUiThread(() -> web.evaluateJavascript(script, null));
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != MIC_REQUEST) return;
        if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            startVoice();
        } else {
            jsError("Microphone permission was denied. Type the command instead.");
        }
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        stopVoice();
        if (web != null) {
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }

    private class MicBridge {
        @JavascriptInterface
        public void startVoice() {
            runOnUiThread(MainActivity.this::startVoice);
        }

        @JavascriptInterface
        public void stopVoice() {
            runOnUiThread(MainActivity.this::stopVoice);
        }

        @JavascriptInterface
        public String serverUrl() {
            return prefs().getString("server_url", "");
        }

        @JavascriptInterface
        public void setServerUrl(String url) {
            prefs().edit().putString("server_url", url == null ? "" : url).apply();
        }
    }
}
