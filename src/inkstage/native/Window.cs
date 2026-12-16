// .NET Framework 4.8. No HTTP socket. Only this process can reach the Python pipe.
using System;
using System.IO;
using System.Drawing;
using System.Reflection;
using System.Text;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

class Program {
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [STAThread]
    static int Main(string[] args) {
        AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs e) {
            string name = new AssemblyName(e.Name).Name;
            if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
            return Assembly.LoadFrom(Path.Combine(args[0], name + ".dll"));
        };
        try {
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Window.Run(args);
            return 0;
        } catch (Exception e) {
            MessageBox.Show(e.ToString(), "Inkstage");
            return 1;
        }
    }
}

class Window : Form {
    const string Home = "https://inkstage.invalid/";
    static readonly SemaphoreSlim gate = new SemaphoreSlim(1, 1);
    static readonly Stream input = Console.OpenStandardInput();
    static readonly Stream output = Console.OpenStandardOutput();
    static readonly JavaScriptSerializer json = new JavaScriptSerializer();
    static CoreWebView2Environment env;
    static string profile;
    static string mode;
    readonly WebView2 view = new WebView2();
    readonly string url;
    bool closing, prompting;
    static int writing;

    public static void Run(string[] args) {
        CoreWebView2Environment.SetLoaderDllFolderPath(args[1]);
        profile = args[2];
        mode = args[4];
        Application.Run(new Window(Home, args[3]));
    }

    Window(string uri, string caption) {
        url = uri;
        Text = "Inkstage   /   " + caption;
        StartPosition = FormStartPosition.CenterScreen;
        Size = mode=="editor" ? new Size(1400,930) : mode=="picker" ? new Size(680,615) : new Size(525,440);
        MinimumSize = new Size(430,375);
        if (mode!="editor") { MaximizeBox=false; TopMost=true; }
        view.Dock = DockStyle.Fill;
        Controls.Add(view);
        Shown += Start;
        FormClosing += CloseRequested;
    }

    async void CloseRequested(object sender, FormClosingEventArgs e) {
        if (closing || view.CoreWebView2 == null) return;
        e.Cancel = true;
        if (prompting) return;
        if (writing > 0) {
            await view.ExecuteScriptAsync("if(typeof toast==='function')toast('正在保存或导入，请稍后再关闭。','info')");
            return;
        }
        prompting=true;
        try {
            var dirty=await view.ExecuteScriptAsync("Boolean(window.inkstageDirty && window.inkstageDirty())");
            if (dirty=="true") {
                await view.ExecuteScriptAsync("window.inkCloseChoice=null; inkConfirm('此窗口还有未保存的草稿。','关闭墨台？','放弃并关闭','继续编辑',true).then(ok=>window.inkCloseChoice=ok)");
                string decision="null";
                while (decision=="null" && !closing && !IsDisposed) {
                    await Task.Delay(100);
                    decision=await view.ExecuteScriptAsync("window.inkCloseChoice");
                }
                if (decision!="true") return;
                await view.ExecuteScriptAsync("window.inkstageDirty=()=>false");
            }
        } catch (InvalidOperationException) { return; }
        finally { prompting=false; }
        closing = true;
        BeginInvoke(new Action(Close));
    }

    async void Start(object s, EventArgs args) {
        try {
            if (env == null) env = await CoreWebView2Environment.CreateAsync(null, profile,
                new CoreWebView2EnvironmentOptions("--disable-background-networking --disable-sync"));
            await view.EnsureCoreWebView2Async(env);
            CoreWebView2 core = view.CoreWebView2;
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.IsWebMessageEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.AddWebResourceRequestedFilter("*", CoreWebView2WebResourceContext.All);
            core.WebResourceRequested += Respond;
            core.NavigationStarting += (o,e) => { e.Cancel = !e.Uri.StartsWith(Home, StringComparison.Ordinal); };
            core.NewWindowRequested += (o,e) => {
                e.Handled = true;
                if (e.Uri.StartsWith(Home, StringComparison.Ordinal))
                    new Window(e.Uri, "预览").Show(this);
            };
            core.Navigate(url);
        } catch (Exception ex) {
            MessageBox.Show(ex.ToString(), "Inkstage");
            closing = true;
            Close();
        }
    }

    // A finite range over a media file without copying an entire movie into RAM.
    class Slice : Stream {
        readonly FileStream file;
        readonly long start, size;
        public Slice(string path, long offset, long count) {
            file = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            start = offset; size = count; Position = 0;
        }
        public override long Length { get { return size; } }
        public override long Position { get { return file.Position-start; } set { file.Position=start+value; } }
        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override int Read(byte[] b,int off,int n) {
            return file.Read(b,off,(int)Math.Max(0,Math.Min(n,size-Position)));
        }
        public override long Seek(long pos, SeekOrigin origin) {
            Position = pos + (origin == SeekOrigin.Begin ? 0 : origin == SeekOrigin.End ? size : Position);
            return Position;
        }
        public override void Flush() {}
        public override void Write(byte[] b,int off,int n) { throw new NotSupportedException(); }
        public override void SetLength(long n) { throw new NotSupportedException(); }
        protected override void Dispose(bool disposing) { if (disposing) file.Dispose(); base.Dispose(disposing); }
    }
    class Reply {
        public int status { get; set; }
        public Dictionary<string,string> headers { get; set; }
        public int length { get; set; }
        public string file { get; set; }
        public long offset { get; set; }
        public Stream data;
    }

    static Reply Exchange(byte[] head, Stream body) {
        output.Write(head,0,head.Length);
        if (body != null) body.CopyTo(output);
        output.Flush();
        var line = new MemoryStream();
        for (;;) {
            int b=input.ReadByte();
            if (b<0) throw new EndOfStreamException();
            if (b==10) break;
            line.WriteByte((byte)b);
        }
        Reply r=json.Deserialize<Reply>(Encoding.UTF8.GetString(line.ToArray()));
        if (r.file != null) r.data = new Slice(r.file,r.offset,long.Parse(r.headers["Content-Length"]));
        else if (r.length>0) {
            byte[] bytes = new byte[r.length];
            for (int i=0; i<bytes.Length;) {
                int got=input.Read(bytes,i,bytes.Length-i);
                if (got==0) throw new EndOfStreamException();
                i+=got;
            }
            r.data = new MemoryStream(bytes,false);
        }
        return r;
    }

    async void Respond(object sender, CoreWebView2WebResourceRequestedEventArgs e) {
        var req=e.Request;
        if (!req.Uri.StartsWith(Home,StringComparison.Ordinal)) {
            e.Response=env.CreateWebResourceResponse(null,403,"Forbidden","");
            return;
        }
        bool write=req.Method=="POST";
        if (write) writing++;
        var hold=e.GetDeferral();
        try {
            var headers=new Dictionary<string,string>();
            foreach (string key in new[]{"Content-Type","X-Inkstage-Client","Origin","Range","If-None-Match"})
                if (req.Headers.Contains(key)) headers[key]=req.Headers.GetHeader(key);
            using (var body=write ? new MemoryStream() : null) {
                if (write && req.Content!=null) { req.Content.CopyTo(body); body.Position=0; }
                byte[] header=Encoding.UTF8.GetBytes(json.Serialize(new {
                    method=req.Method,path=new Uri(req.Uri).PathAndQuery,headers=headers,
                    length=body==null ? 0 : body.Length
                })+"\n");
                await gate.WaitAsync();
                Reply reply;
                try { reply=await Task.Run(()=>Exchange(header,body)); }
                finally { gate.Release(); }
                if (mode!="editor" && reply.status == 205) {
                    e.Response=env.CreateWebResourceResponse(null,205,"Reset Content","");
                    closing=true; BeginInvoke(new Action(Close)); return;
                }
                if (reply.status == 423) {
                    e.Response=env.CreateWebResourceResponse(null,423,"Locked","");
                    closing=true;
                    BeginInvoke(new Action(Close));
                    return;
                }
                var result=env.CreateWebResourceResponse(reply.data,reply.status,reply.status<400?"OK":"Error","");
                foreach(var pair in reply.headers) result.Headers.AppendHeader(pair.Key,pair.Value);
                e.Response=result;
            }
        } catch (Exception ex) {
            Console.Error.WriteLine(ex);
            e.Response=env.CreateWebResourceResponse(null,500,"Error","");
        } finally { if (write) writing--; hold.Complete(); }
    }
}
