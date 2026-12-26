import { common } from '@kit.AbilityKit';
import { webview } from '@kit.ArkWeb';
import { preferences } from '@kit.ArkData';
import { util } from '@kit.ArkTS';

@Entry
@ComponentV2
struct Index {
  @Local showSetup: boolean = true;
  @Local ip: string = '';
  @Local port: string = '6866';
  @Local status: string = '填写 IP 和端口后点「连接」';
  @Local serverUrl: string = '';
  private controller: webview.WebviewController = new webview.WebviewController();
  private bridge: C1Bridge | null = null;
  private prefs: preferences.Preferences | null = null;

  aboutToAppear(): void {
    this.bridge = new C1Bridge(
      () => this.backToSetup(),
      () => this.loadBundledUi()
    );
    this.loadAddress();
  }

  private hostContext(): common.UIAbilityContext | undefined {
    return this.getUIContext().getHostContext() as common.UIAbilityContext | undefined;
  }

  private toast(message: string): void {
    this.getUIContext().getPromptAction().showToast({ message: message, duration: 2500 });
  }

  private async loadAddress(): Promise<void> {
    const context = this.hostContext();
    if (context === undefined) {
      return;
    }
    try {
      this.prefs = await preferences.getPreferences(context, 'c1review');
      const ip = await this.prefs.get('ip', '') as string;
      const port = await this.prefs.get('port', 6866) as number;
      if (ip.length > 0) {
        this.ip = ip;
      }
      if (port > 0) {
        this.port = String(port);
      }
    } catch (e) {
      // First run / preferences unavailable: keep the defaults.
    }
  }

  private saveAddress(ip: string, port: number): void {
    const store = this.prefs;
    if (store === null) {
      return;
    }
    store.put('ip', ip);
    store.put('port', port);
    store.flush().catch(() => {});
  }

  private connect(): void {
    let ip = this.ip.trim();
    const port = Number(this.port.trim());
    if (ip.length === 0) {
      this.status = '请填写 IP 地址';
      return;
    }
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      this.status = '端口要在 1–65535 之间';
      return;
    }
    if (ip.startsWith('http://') || ip.startsWith('https://')) {
      ip = ip.replace(/^https?:\/\//, '').replace(/\/.*$/, '');
    }
    this.serverUrl = 'http://' + ip + ':' + port + '/';
    this.saveAddress(ip, port);
    this.status = '正在连接 ' + ip + ':' + port + '…';
    this.showSetup = false;
  }

  private backToSetup(): void {
    this.showSetup = true;
    this.status = '修改地址后点「连接」';
  }

  onBackPress(): boolean {
    if (!this.showSetup) {
      this.backToSetup();
      return true;
    }
    return false;
  }

  private attachBridge(): void {
    if (this.bridge === null) {
      return;
    }
    try {
      this.controller.registerJavaScriptProxy(this.bridge, 'C1Host',
        ['openSetup', 'reloadUi', 'isPro']);
    } catch (e) {
      this.toast('原生桥接初始化失败');
    }
  }

  private loadBundledUi(): void {
    if (this.serverUrl.length === 0) {
      return;
    }
    const context = this.hostContext();
    if (context === undefined) {
      return;
    }
    try {
      const res = context.resourceManager;
      const dec = util.TextDecoder.create('utf-8');
      let html = dec.decodeToString(res.getRawFileContentSync('www/index.html'));
      const css = dec.decodeToString(res.getRawFileContentSync('www/style.css'));
      let js = dec.decodeToString(res.getRawFileContentSync('www/app.js'));
      const styleTag = '<link rel="stylesheet" href="/style.css">';
      const scriptTag = '<script src="/app.js"></script>';
      if (!html.includes(styleTag) || !html.includes(scriptTag)) {
        throw new Error('bundled ui tags missing');
      }
      html = html.replace(styleTag, '<style>\n' + css + '\n</style>');
      js = js.split('</script').join('<\\/script');
      html = html.replace(scriptTag,
        '<script>window.C1_NO_SW = true;</script>\n<script>\n' + js + '\n</script>');
      this.controller.loadData(html, 'text/html', 'UTF-8', this.serverUrl, this.serverUrl);
    } catch (e) {
      this.toast('界面加载失败：' + JSON.stringify(e));
    }
  }

  @Builder
  SetupPage() {
    Column({ space: 14 }) {
      Text('CL Review')
        .fontSize(30)
        .fontWeight(FontWeight.Bold)
        .fontColor('#e8ecf2')
        .width('100%')
      Text('连接 CL Review 服务端')
        .fontSize(14)
        .fontColor('#8b93a1')
        .width('100%')
      Row({ space: 8 }) {
        TextInput({ text: this.ip, placeholder: 'IP  192.168.1.10' })
          .type(InputType.Normal)
          .height(46)
          .layoutWeight(1)
          .backgroundColor('#151a22')
          .fontColor('#e8ecf2')
          .placeholderColor('#5c6472')
          .onChange((value: string) => { this.ip = value; })
        TextInput({ text: this.port, placeholder: '端口' })
          .type(InputType.Number)
          .maxLength(5)
          .width(78)
          .height(46)
          .backgroundColor('#151a22')
          .fontColor('#e8ecf2')
          .placeholderColor('#5c6472')
          .onChange((value: string) => { this.port = value; })
        Button('连接')
          .height(46)
          .onClick(() => { this.connect(); })
      }
      .width('100%')
      .margin({ top: 10 })

      Text(this.status)
        .fontSize(13)
        .fontColor('#8b93a1')
        .width('100%')
      Text('只读版 · 图片不可下载')
        .fontSize(12)
        .fontColor('#7b8494')
        .width('100%')
        .margin({ top: 4 })
      Blank()
      Text('手机 / 平板与运行 CL Review 服务端的电脑需在同一局域网。')
        .fontSize(12)
        .fontColor('#6d7787')
        .lineHeight(19)
        .width('100%')
    }
    .width('100%')
    .height('100%')
    .padding({ left: 22, right: 22, top: 48, bottom: 24 })
    .alignItems(HorizontalAlign.Start)
  }

  @Builder
  WebPage() {
    Web({ src: 'about:blank', controller: this.controller })
      .width('100%')
      .height('100%')
      .backgroundColor('#0d0f12')
      .javaScriptAccess(true)
      .domStorageAccess(true)
      .fileAccess(false)
      .onlineImageAccess(true)
      .cacheMode(CacheMode.Online)
      .onContextMenuShow(() => true)
      .onControllerAttached(() => {
        this.attachBridge();
        this.loadBundledUi();
      })
  }

  build() {
    Column() {
      if (this.showSetup) {
        this.SetupPage()
      } else {
        this.WebPage()
      }
    }
    .width('100%')
    .height('100%')
    .backgroundColor('#0d0f12')
  }
}

class C1Bridge {
  private onOpenSetup: () => void;
  private onReload: () => void;

  constructor(onOpenSetup: () => void, onReload: () => void) {
    this.onOpenSetup = onOpenSetup;
    this.onReload = onReload;
  }

  openSetup(): void {
    setTimeout(() => { this.onOpenSetup(); }, 0);
  }

  reloadUi(): void {
    setTimeout(() => { this.onReload(); }, 0);
  }

  isPro(): boolean {
    return false;
  }
}
