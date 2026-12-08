package com.haddol7.mission;

import android.annotation.SuppressLint;
import android.content.Context;
import android.graphics.Bitmap;
import android.hardware.GeomagneticField;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.net.Uri;
import android.os.Build;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.util.Base64;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import org.json.JSONObject;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.function.Consumer;

final class HuntScreen implements SensorEventListener {
    private static final String ORIGIN = "https://mission-ui.invalid/";
    private static final Set<String> FILES = new java.util.HashSet<>(java.util.Arrays.asList(
            "index.html", "hunt.css", "transport.js", "mission-calendar.js", "hunt.js", "leaflet/leaflet.js", "leaflet/leaflet.css"));
    final WebView view;
    private final MainActivity activity;
    private final MissionApi api;
    private final ExecutorService network;
    private final SensorManager sensors;
    private final Consumer<Boolean> leave;
    private final String prefix, config, photo;
    private final int target;
    private final boolean editor;
    private boolean closed;
    private int previousUiFlags, previousBarBehavior, previouslyVisibleBars;
    private float declination;
    private long lastHeading;
    private final float[] matrix = new float[9];

    @SuppressLint("SetJavaScriptEnabled")
    HuntScreen(MainActivity activity, MissionApi api, ExecutorService network, JSONObject mission,
               int target, boolean editor, Consumer<Boolean> leave) {
        this(activity, api, network, mission, target, editor, 0, leave);
    }

    @SuppressLint("SetJavaScriptEnabled")
    HuntScreen(MainActivity activity, MissionApi api, ExecutorService network, JSONObject mission,
               int target, boolean editor, int settingsRoom, Consumer<Boolean> leave) {
        this.activity=activity; this.api=api; this.network=network; this.target=target; this.editor=editor; this.leave=leave;
        this.prefix="missions/"+mission.optInt("id")+"/";
        photo=mission.optString("reference_image_url", "");
        String mode = settingsRoom > 0 ? "settings" : editor ? "edit" : "radar";
        config=MainActivity.object("mission",mission.optInt("id"),"target",target,"mode",mode,"name",mission.optString("name"),
                "scheduleKind",mission.optString("schedule_kind","any"),"scheduleStart",mission.opt("schedule_start"),
                "condition",mission.optString("condition"),"radius",mission.optInt("radius_m",50),
                "center",mission.opt("map_center")).toString();
        settingsRoute=settingsRoom>0?"rooms/"+settingsRoom+"/"+prefix+"settings/":null;
        sensors=(SensorManager)activity.getSystemService(Context.SENSOR_SERVICE);
        view=new WebView(activity);
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setAllowContentAccess(false);
        view.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView w, WebResourceRequest r){return true;}
            @Override public WebResourceResponse shouldInterceptRequest(WebView w, WebResourceRequest request) {
                Uri uri=request.getUrl();
                if("https".equals(uri.getScheme()) && "tile.openstreetmap.org".equals(uri.getHost())
                        && !request.isForMainFrame() && uri.getPath()!=null && uri.getPath().matches("/[0-9]+/[0-9]+/[0-9]+\\.png"))return null;
                String route=uri.toString();
                if(route.startsWith(ORIGIN)){
                    String file=route.substring(ORIGIN.length());
                    if(FILES.contains(file))try{
                        String type=file.endsWith(".js")?"application/javascript":file.endsWith(".css")?"text/css":"text/html";
                        return new WebResourceResponse(type,"utf-8",activity.getAssets().open(file));
                    }catch(IOException ignored){ }
                }
                return new WebResourceResponse("text/plain","utf-8",new ByteArrayInputStream(new byte[0]));
            }
        });
        view.addJavascriptInterface(new Bridge(),"HuntNative");
        if (!editor) enterRadarFullscreen();
        view.loadUrl(ORIGIN+"index.html");
    }

    private void enterRadarFullscreen() {
        View decor = activity.getWindow().getDecorView();
        if (Build.VERSION.SDK_INT >= 30 && activity.getWindow().getInsetsController() != null) {
            WindowInsetsController bars = activity.getWindow().getInsetsController();
            WindowInsets insets = decor.getRootWindowInsets();
            for (int type : new int[]{WindowInsets.Type.statusBars(), WindowInsets.Type.navigationBars()}) {
                if (insets == null || insets.isVisible(type)) previouslyVisibleBars |= type;
            }
            previousBarBehavior = bars.getSystemBarsBehavior();
            bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            bars.hide(WindowInsets.Type.systemBars());
        } else {
            previousUiFlags = decor.getSystemUiVisibility();
            decor.setSystemUiVisibility(previousUiFlags | View.SYSTEM_UI_FLAG_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    private void restoreBars() {
        if (Build.VERSION.SDK_INT >= 30 && activity.getWindow().getInsetsController() != null) {
            WindowInsetsController bars = activity.getWindow().getInsetsController();
            bars.setSystemBarsBehavior(previousBarBehavior);
            bars.show(previouslyVisibleBars);
        } else activity.getWindow().getDecorView().setSystemUiVisibility(previousUiFlags);
    }
    private void script(String js){if(!closed)view.evaluateJavascript(js,null);}
    private void reply(int id,Object data,String error){
        String value=data==null?"null":data instanceof String?JSONObject.quote((String)data):data.toString();
        activity.runOnUiThread(()->script("window.huntReply?.("+id+","+value+","+JSONObject.quote(error==null?"":error)+")"));
    }
    private final String settingsRoute;
    private class Bridge {
        @JavascriptInterface public String config(){return config;}
        @JavascriptInterface public void leave(boolean camera){activity.runOnUiThread(()->{if(!closed)leave.accept(camera&&!editor);});}
        @JavascriptInterface public void stopCompass(){activity.runOnUiThread(()->sensors.unregisterListener(HuntScreen.this));}
        @JavascriptInterface public void request(int id,String operation,String json){
            activity.runOnUiThread(()->{
                if(closed)return;
                if("fix".equals(operation)){
                    double accuracyLimit=editor?30:Double.MAX_VALUE;
                    activity.huntFix(accuracyLimit,fix->{
                        declination=new GeomagneticField((float)fix.getLatitude(),(float)fix.getLongitude(),(float)fix.getAltitude(),System.currentTimeMillis()).getDeclination();
                        JSONObject data=new JSONObject();
                        try{CurrentLocation.putFix(data,fix,accuracyLimit);reply(id,data,null);}
                        catch(Exception e){reply(id,null,MainActivity.errorMessage(e));}
                    },reason->reply(id,null,reason));
                }else if("compass".equals(operation)){
                    Sensor sensor=sensors.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR);
                    if(sensor==null || !sensors.registerListener(HuntScreen.this,sensor,SensorManager.SENSOR_DELAY_UI))
                        reply(id,null,"이 기기에 사용 가능한 방향 센서가 없어요.");
                    else reply(id,null,null);
                }else network.execute(()->{
                    try{
                        JSONObject data=new JSONObject(json);
                        switch(operation){
                            case "read": if(editor){reply(id,api.get(prefix+"treasure/"),null);return;}break;
                            case "save": if(editor){reply(id,api.post(prefix+"treasure/",data),null);return;}break;
                            case "settings": if(settingsRoute!=null){reply(id,api.post(settingsRoute,data),null);return;}break;
                            case "hint": if(!editor){reply(id,api.post(prefix+"radar/",data),null);return;}break;
                            case "photo": case "silhouette":
                                String url="photo".equals(operation)?photo:("/api/v1/"+prefix+"silhouette/?target="+target);
                                if(url.isEmpty())throw new IOException("등록 사진이 없습니다.");
                                Bitmap bitmap=api.image(url);
                                if(bitmap==null)throw new IOException("사진을 열 수 없어요.");
                                try(ByteArrayOutputStream out=new ByteArrayOutputStream()){
                                    bitmap.compress(Bitmap.CompressFormat.PNG,100,out);
                                    reply(id,"data:image/png;base64,"+Base64.encodeToString(out.toByteArray(),Base64.NO_WRAP),null);
                                }finally{bitmap.recycle();}
                                return;
                            default: break;
                        }
                        reply(id,null,"지원하지 않는 작업입니다.");
                    }catch(Exception e){reply(id,null,MainActivity.errorMessage(e));}
                });
            });
        }
    }
    @Override public void onSensorChanged(SensorEvent event){
        if(event.timestamp-lastHeading<80_000_000L)return;
        lastHeading=event.timestamp;
        SensorManager.getRotationMatrixFromVector(matrix,event.values);
        double east=-matrix[2],north=-matrix[5];
        if(Math.hypot(east,north)<.2 || event.accuracy==SensorManager.SENSOR_STATUS_UNRELIABLE){script("window.huntHeading?.(null)");return;}
        double heading=(Math.toDegrees(Math.atan2(east,north))+declination+360)%360;
        script("window.huntHeading?.("+heading+")");
    }
    @Override public void onAccuracyChanged(Sensor sensor,int accuracy){}
    void back(){script("if(window.huntBack)window.huntBack();else HuntNative.leave(false)");}
    void pause(){sensors.unregisterListener(this);script("window.huntPause?.()");}
    void close(){
        if(closed)return;
        closed=true;sensors.unregisterListener(this);
        if (!editor) restoreBars();
        view.removeJavascriptInterface("HuntNative");
        if(view.getParent() instanceof android.view.ViewGroup)((android.view.ViewGroup)view.getParent()).removeView(view);
        view.destroy();
    }
}
