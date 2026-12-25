# 本地模型与分割

按部件选用。已有清晰分层时，先[原生重组](workflow.md)。本机脚本各用自己的环境。没有模型时可用原稿的图层、空隙矩形或手工黑白选区。分割与补画各自保留输入、候选、版本和选择理由。

## 提示点与框

[Meta SAM 2.1](https://github.com/facebookresearch/sam2) 适用于明显轮廓、较大的同一物体和混在一个图层的边界。模型按点或框提出可见区域，我负责判断内容归属与空间关系。不会自动给出物体名称、发丝半透明度、完整遮挡后景或动画层序。

```powershell
$s = '.agents/skills/animation-artwork/scripts'
$ai = 'python'  # 在已安装下方模型依赖的环境中运行
$project = 'artworks/作品/animation'
& "$s/models.ps1" -Size small
& $ai -B -X utf8 "$s/segment.py" "$project/read-01/source.png" --size small --box 260 100 735 600 --yes 400 300 --no 700 110 --out "$project/mask-01"
```

从原画选点，不照搬示例数字。左上为原点。正点落在要保留的区域，负点落在邻接的发束、衣服或背景。可重复 `--yes X Y` 和 `--no X Y`。需有正点或框。用 `--crop L T R B` 带相邻区域重算，所有点、框、裁片始终以全图坐标指定。右边与下边为开区间。只接受静态全画幅 PNG，透明处按中性灰观察。现有透明信息优先以 KRA 为准。

输出三张整幅坐标的透明 PNG 与 `candidates.json`。各候选均应回到原图对照，重点检查发缝、原画的柔边和漏选。分数是预测值。差异集中在轮廓时先改提示、改裁片或比较 `--size large`。边界来回跳动就改用原生选区或蒙版。遮挡顺序和半透明问题不靠增大分割模型解决。

启动时只读本地权重，CUDA 不可用时自动用 CPU，可指定 `--device cpu`。请在独立的 Python 环境中安装 PyTorch、支持 Sam2Model 的 Transformers、Safetensors 和 Pillow。检查脚本默认离线，确需在授权下补装时给 `models.ps1` 加 `-Download`，按固定版本下载并核对权重 SHA-256。两份脚本默认共用用户目录下的 `.cache/artlab/segmentation`。自定义目录时，给检查脚本的 `-Root` 和分割脚本的 `--models` 传入同一路径。权重留在模型库，许可见官方 [Small](https://huggingface.co/facebook/sam2.1-hiera-small) 和 [Large](https://huggingface.co/facebook/sam2.1-hiera-large) 模型卡。SAM 3 需要额外授权，当前脚本不依赖它。

## 动漫角色拆层

[See-through](https://github.com/shitagaki-lab/see-through) 可对轮廓清晰的单人角色试做带推测补画的分层。不要将可用的分层原作压平重拆。复杂背景和多人先独立处理。模型可能改动眼睛、饰品、光影和手部，结果只作候选。输入、分辨率和原稿基准要能对齐。如果输出重排了大小或构图，先在独立工程检查，不能直接套回原坐标。

下面的示例需要另外配置 See-through 适配脚本和包含 Pillow、psd-tools 的 Python 环境。将 `SEE_THROUGH_HOME` 设为包含 `split.py` 和 `.venv` 的工具目录。该适配脚本未随本仓库发布。

```powershell
$see = $env:SEE_THROUGH_HOME
$psd = "$see/.venv/Scripts/python.exe"
$s = '.agents/skills/animation-artwork/scripts'
$project = 'artworks/作品/animation'
& $psd -B -X utf8 "$see/split.py" --check
& $psd -B -X utf8 "$see/split.py" "$project/角色.png" --resolution 768 --depth 512 --steps 12 --out "$project/see-01"
& $psd -B -X utf8 "$s/psd.py" unpack "$project/see-01/run.json" "$project/plates-01"
& .venv/Scripts/python.exe -B -X utf8 "$s/artwork.py" "$project/plates-01/plates.json" --plates --out "$project/kra-01"
```

上述低步数用于检查接入。正式参数参考所用适配脚本的说明。显卡紧张时顺序运行各阶段，避免与其他生成任务抢占。核对 `run.json` 中的 `review_occlusion`。保留深度 PSD 和原彩稿。桥接只接受这套工具输出的普通 RGBA 像素层及其兼容稿，逐层保留偏移和顺序，拒绝尚有额外蒙版或特殊混合的文件。KRA 导入后在原尺寸与深浅底上观察，逐层开关核对眼镜、眉眼、前后发及衣装的遮挡。
