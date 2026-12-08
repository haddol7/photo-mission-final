package com.haddol7.mission;

import android.app.Instrumentation;
import android.content.Intent;
import androidx.test.platform.app.InstrumentationRegistry;
import org.json.JSONObject;
import org.junit.Test;
import static org.junit.Assert.*;
import static org.junit.Assume.assumeTrue;
import java.io.File;
import java.io.FileInputStream;
import java.util.Scanner;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicReference;

/** Opt-in integration against the disposable loopback Django fixture. */
public class TreasureFlowTest {
    private final Instrumentation runner=InstrumentationRegistry.getInstrumentation();
    private final ExecutorService network=Executors.newSingleThreadExecutor();
    private HuntScreen screen;
    private MainActivity activity;
    private final AtomicReference<Boolean> left=new AtomicReference<>();

    private String js(String code)throws Exception {
        CountDownLatch ready=new CountDownLatch(1);
        AtomicReference<String> value=new AtomicReference<>();
        runner.runOnMainSync(()->screen.view.evaluateJavascript(code,v->{value.set(v);ready.countDown();}));
        assertTrue(ready.await(5,TimeUnit.SECONDS));
        return value.get();
    }
    private void until(String code)throws Exception{
        for(int i=0;i<100;i++){if("true".equals(js(code)))return;Thread.sleep(100);}
        fail("Timed out: "+code+" status="+js("document.querySelector('#hunt-message')?.textContent"));
    }
    private void open(MissionApi api,JSONObject mission,int target,boolean editor){
        open(api,mission,target,editor,0);
    }
    private void open(MissionApi api,JSONObject mission,int target,boolean editor,int settingsRoom){
        runner.runOnMainSync(()->{
            if(screen!=null)screen.close();
            android.widget.LinearLayout page=activity.page();
            screen=new HuntScreen(activity,api,network,mission,target,editor,settingsRoom,left::set);
            page.addView(screen.view,new android.widget.LinearLayout.LayoutParams(-1,-1));
        });
    }
    @Test public void mapAndRadarUseTheSameRegisteredTarget()throws Exception{
        assumeTrue("Requires disposable server and fixture", "true".equals(InstrumentationRegistry.getArguments().getString("huntFixture")));
        File input=new File(runner.getTargetContext().getCacheDir(),"hunt-fixture.json");
        JSONObject fixture;
        try(Scanner scanner=new Scanner(new FileInputStream(input),"UTF-8")){fixture=new JSONObject(scanner.useDelimiter("\\A").next());}
        String base="http://127.0.0.1:18981";
        MissionApi host=new MissionApi(base,fixture.getJSONObject("host").getString("token"));
        MissionApi member=new MissionApi(base,fixture.getJSONObject("member").getString("token"));
        int missionId=fixture.getInt("mission"),target=fixture.getInt("target");
        JSONObject mission=host.list("rooms/"+fixture.getInt("room")+"/missions/").getJSONObject(0);
        String route="missions/"+missionId+"/treasure/";
        activity=(MainActivity)runner.startActivitySync(new Intent(runner.getTargetContext(),MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        try{
            open(host,mission,target,true);
            until("!!document.querySelector('#angle')");
            // First exercise skip, then restore a known camera/viewpoint for both devices.
            js("document.querySelector('#skip').click()");until("!!document.querySelector('.result')");
            assertTrue(host.get(route).isNull("pose"));
            js("window.huntBack()");until("!!document.querySelector('#angle')");
            js("const map=document.querySelector('.hunt-map');function tapAt(x,y){const r=map.getBoundingClientRect();map.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:r.left+r.width*x,clientY:r.top+r.height*y}));}tapAt(.65,.35);document.querySelector('[data-point=camera]').click();tapAt(.4,.65);const s=document.querySelector('#angle');s.value=78;s.dispatchEvent(new Event('input'));");
            until("!document.querySelector('#save').disabled");
            js("window.huntBack();document.querySelector('#next').click();document.querySelector('#save').click()");
            until("document.querySelector('.result')?.textContent.includes('78°')");
            JSONObject pose=host.get(route).getJSONObject("pose");
            assertEquals(78,pose.getInt("heading"));
            assertTrue(member.list("rooms/"+fixture.getInt("room")+"/missions/").getJSONObject(0).getBoolean("treasure_available"));
            int room=fixture.getInt("room");
            open(host,mission,target,true,room);
            until("!!document.querySelector('.calendar-day')");
            js("document.querySelector('[data-kind=daily]').click();document.querySelector('.calendar-day').click();document.querySelector('#next').click()");
            until("!!document.querySelector('#radius')");
            js("document.querySelector('#radius').value=65;document.querySelector('#radius').dispatchEvent(new Event('input'));document.querySelector('#save').click()");
            for(int i=0;i<80 && left.get()==null;i++)Thread.sleep(100);
            assertEquals(Boolean.FALSE,left.getAndSet(null));
            JSONObject card=member.list("rooms/"+room+"/missions/").getJSONObject(0);
            assertEquals("daily",card.getString("schedule_kind"));
            assertEquals(65,card.getInt("radius_m"));
            assertTrue(card.getBoolean("gps_enabled"));
            host.post("rooms/"+room+"/hunt/",new JSONObject());
            open(member,mission,target,false);
            until("!!document.querySelector('#activate') && document.querySelector('.shape img').naturalWidth>0");
            until("(()=>{const r=document.querySelector('#hunt').getBoundingClientRect();return r.top===0 && r.left===0 && Math.abs(r.height-innerHeight)<=1 && Math.abs(r.width-innerWidth)<=1 && document.querySelector('#hunt-capture').getBoundingClientRect().bottom<=innerHeight+1})()");
            if(android.os.Build.VERSION.SDK_INT>=30){
                runner.runOnMainSync(()->{
                    android.view.WindowInsets insets=screen.view.getRootWindowInsets();
                    assertFalse(insets.isVisible(android.view.WindowInsets.Type.statusBars()));
                    assertFalse(insets.isVisible(android.view.WindowInsets.Type.navigationBars()));
                });
            }
            // Simulate only the phone readings; all hints and saves use authenticated HTTP.
            js("huntIO.fix=async()=>("+pose.getJSONObject("object")+");huntIO.headings=async(cb)=>{window.testHeading=cb;cb(78)};document.querySelector('#activate').click()");
            until("document.querySelector('#score')?.textContent==='100점'");
            js("window.testHeading(258)");until("document.querySelector('#score').textContent==='0점'");
            js("window.testHeading(78)");until("!document.querySelector('#hunt-capture').disabled");
            js("document.querySelector('#hunt-capture').click()");
            for(int i=0;i<40 && left.get()==null;i++)Thread.sleep(50);
            assertEquals(Boolean.TRUE,left.get());
            left.set(null);
            open(host,card,target,true,room);
            until("!!document.querySelector('.calendar-day')");
            js("document.querySelector('#next').click();window.huntBack()");
            until("document.querySelector('[data-kind=daily]')?.getAttribute('aria-pressed')==='true'");
            js("document.querySelector('#next').click();document.querySelector('#skip').click();document.querySelector('#cancel').click()");
            assertTrue(host.get(route).has("pose") && !host.get(route).isNull("pose"));
            js("document.querySelector('#skip').click();document.querySelector('#confirm').click()");
            for(int i=0;i<80 && left.get()==null;i++)Thread.sleep(100);
            assertEquals(Boolean.FALSE,left.get());
            assertTrue(host.get(route).isNull("pose"));
        }finally{
            runner.runOnMainSync(()->{if(screen!=null)screen.close();activity.finish();});
            network.shutdownNow();
        }
    }
}
