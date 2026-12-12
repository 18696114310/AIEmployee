"""中文名转拼音 id。零第三方依赖，收录常用字；生僻字不猜，交给人工填。

拼音只用于生成 id（机器键），显示名仍保留中文原名。一个字一个音节，
连续英文/数字并成一段，其余分隔符丢弃。例：严法布 -> yan-fa-bu。
"""
from __future__ import annotations

import re

# 常用字表。按拼音分组，一行一个音节：音节 + 该音节的常用字。
# 没收录的字不猜——宁可让人补一个 id，也不要生成一个错误的机器键。
_GROUPS = """
a 啊阿
ai 爱艾哀碍
an 安岸案按暗
ang 昂
ao 奥傲敖
ba 八巴拔把爸罢
bai 白百摆败拜
ban 半办班般板版伴
bang 帮邦榜膀
bao 包保报宝抱暴
bei 北背备被倍贝杯
ben 本奔
bi 比必笔币避闭壁毕
bian 边变便编遍
biao 表标
bie 别
bin 宾彬
bing 病并冰兵丙
bo 波播博柏伯勃
bu 不布部步补捕
cai 才材财采彩菜
can 参残灿
cang 仓藏
cao 操草曹
ce 测策册
ceng 层曾
cha 查察差茶
chan 产铲阐
chang 长场常厂唱尝偿
chao 超朝潮炒抄
che 车扯撤
chen 陈沉晨臣尘
cheng 成城程称承诚撑
chi 吃迟持池齿赤尺
chong 充冲虫重崇
chou 抽愁仇筹丑
chu 出处初除楚储触
chuan 传船川穿串
chuang 创窗床闯
chui 吹垂锤
chun 春纯唇
ci 次此词刺磁慈
cong 从聪丛
cu 粗促醋
cui 脆翠催
cun 存村寸
cuo 错措
da 大达答打
dai 带代待袋戴贷呆
dan 单但淡蛋担丹弹
dang 当党挡荡
dao 道到倒岛导刀盗
de 的得德
deng 等登灯邓
di 地第低底迪敌笛抵
dian 点电店典垫殿
diao 调掉钓雕
ding 定顶订丁盯鼎
dong 东动冬懂董洞
dou 都斗豆抖陡
du 度读独杜督毒渡
duan 段断短端
dui 对队兑
dun 顿盾蹲
duo 多朵夺躲舵
e 饿恶额俄鹅
en 恩
er 而二儿耳
fa 发法乏伐罚阀
fan 反饭范犯凡烦翻繁返
fang 方房放防访芳纺
fei 非飞费肥废肺
fen 分份粉奋愤纷
feng 风丰封峰锋蜂冯逢缝
fu 服福复富负父付夫扶妇浮符府腐辅
gai 改盖概
gan 干感敢甘肝杆竿
gang 刚钢岗港纲
gao 高告搞稿膏糕
ge 个各格哥歌革隔阁葛
gei 给
gen 根跟
geng 更耕耿梗
gong 工公功共供宫弓攻恭巩
gou 够构购沟狗勾
gu 古故固顾谷股骨鼓估
gua 挂瓜刮
guai 怪乖
guan 关管观官惯冠罐
guang 光广逛
gui 归规贵鬼桂柜轨
gun 滚棍
guo 国过果锅郭裹
hai 还海孩害
han 汉寒含喊汗韩函旱
hang 行航杭
hao 好号毫豪耗浩
he 和合何河核盒贺赫荷
hei 黑
hen 很狠恨
heng 横恒衡
hong 红宏洪虹轰烘
hou 后候厚侯喉
hu 护户胡湖虎忽呼壶狐糊互
hua 化花华话画划滑
huai 坏怀槐
huan 换欢环缓幻唤
huang 黄皇慌晃荒煌凰
hui 会回汇慧惠辉灰恢悔
hun 混婚魂
huo 或活火获货伙霍
ji 几机计记急级极集即季技济既纪继击鸡积奇迹激吉
jia 家加价假架甲佳嘉夹
jian 见间建件检简坚监减渐尖键健舰箭
jiang 江将讲降奖姜蒋
jiao 教叫较交角脚焦郊娇
jie 接结解界节街阶介借姐洁杰截皆
jin 进近今金紧仅尽禁斤津筋锦
jing 经京精静净敬竟境镜竞警景惊晶
jiu 九久就酒救旧舅
ju 举据居局具剧距句巨聚拒俱菊
juan 卷捐娟
jue 觉决绝掘
jun 军君均菌俊
kai 开凯慨
kan 看刊砍坎
kang 康抗扛炕
kao 考靠烤
ke 可科课克客刻颗渴柯
ken 肯垦
kong 空控恐孔
kou 口扣寇
ku 苦库裤哭枯
kua 夸垮跨
kuai 快块筷
kuan 宽款
kuang 况矿框狂
kui 亏奎葵愧
kun 困昆捆
kuo 扩阔括
la 拉啦辣腊蜡
lai 来赖莱
lan 蓝兰拦篮懒烂览
lang 浪狼郎廊
lao 老劳牢涝
le 了乐勒
lei 类累泪雷蕾肋
leng 冷愣
li 里理立力李利例离历厉励丽莉礼
lian 连联练脸炼恋莲廉
liang 两量亮良凉梁粮辆谅
liao 聊料疗辽廖
lie 列烈裂劣猎
lin 林临邻灵淋磷鳞
ling 领令另零龄铃陵玲聆
liu 六流留刘柳
long 龙笼隆聋垄
lou 楼漏搂陋
lu 路陆录鹿鲁卢炉露芦
lv 绿律旅虑滤吕
luan 乱卵
lue 略
lun 论轮伦
luo 落罗洛络螺裸
ma 马吗妈麻码骂
mai 买卖麦迈
man 满慢漫曼蛮
mang 忙盲芒莽
mao 猫毛冒帽贸茂貌
me 么
mei 美每妹梅媒煤没眉
men 们门闷
meng 梦孟猛蒙盟
mi 米密蜜秘迷弥觅
mian 面棉免眠绵
miao 秒苗描庙妙
mie 灭蔑
min 民敏
ming 明名命鸣铭
mo 模摸末莫墨默磨魔沫漠
mou 某谋牟
mu 木目母慕幕墓牧穆
na 那拿哪纳娜
nai 奶耐乃
nan 南难男
nao 闹脑恼挠
ne 呢
nei 内
neng 能
ni 你尼泥逆拟昵
nian 年念粘碾
niang 娘酿
niao 鸟尿
nie 捏聂
nin 您
ning 宁凝拧
niu 牛扭纽
nong 农浓弄
nu 努怒奴
nv 女
nuan 暖
nuo 诺挪
ou 欧偶呕
pa 怕爬帕趴
pai 排牌派拍
pan 判盘盼叛攀
pang 旁胖庞
pao 跑泡炮抛袍
pei 配培陪佩赔
pen 喷盆
peng 朋碰彭棚膨蓬
pi 皮批披匹脾疲屁
pian 片篇偏骗
piao 票飘漂
pin 品贫频
ping 平评凭苹瓶屏乒
po 破坡泼婆迫
pu 普铺扑朴谱浦
qi 七起气器奇其期旗骑棋齐企启妻
qia 恰洽
qian 前钱千签欠牵铅浅潜谦歉
qiang 强抢枪墙腔
qiao 桥巧敲乔瞧悄
qie 切且窃
qin 亲秦琴勤钦侵
qing 清青轻情请庆晴擎
qiong 穷琼
qiu 求秋球丘囚
qu 去取区曲趣渠驱屈
quan 全权圈泉拳劝
que 却确缺雀
qun 群
ran 然燃染
rang 让壤嚷
rao 绕饶扰
re 热惹
ren 人认任忍仁刃
reng 仍扔
ri 日
rong 容荣融绒熔
rou 肉柔
ru 如入乳儒辱
ruan 软
rui 锐瑞睿
run 润闰
ruo 若弱
sa 撒洒
sai 赛塞
san 三散伞
sang 桑丧
sao 扫嫂骚
se 色涩
sen 森
sha 沙杀纱傻厦
shai 晒
shan 山善闪扇衫删珊
shang 上商伤尚赏
shao 少烧稍绍哨
she 设社射蛇舍舌涉
shen 深身神审甚申伸渗慎
sheng 生声升胜省盛圣剩
shi 十时是事实使世市式试石识史士视失施诗湿狮始势饰
shou 手收受首守寿授售
shu 书数术树输熟舒殊叔署鼠蜀
shua 刷耍
shuai 帅摔衰
shuan 栓
shuang 双爽霜
shui 水睡税谁
shun 顺瞬
shuo 说硕烁
si 四思斯私死司丝寺似
song 送松宋颂耸
sou 搜艘
su 速素诉塑苏俗肃
suan 算酸
sui 岁随虽碎隧穗
sun 孙损笋
suo 所索锁缩琐
ta 他她它塔踏塌
tai 太台态泰抬胎
tan 谈探弹摊滩坛炭叹坦
tang 唐糖汤趟躺烫堂膛
tao 套逃桃陶讨涛
te 特
teng 腾疼藤
ti 提题体踢蹄梯
tian 天田甜填添
tiao 条调跳挑
tie 铁贴帖
ting 听停庭厅挺艇亭
tong 通同统痛铜童桶筒
tou 头投透偷
tu 图土突途吐兔屠
tuan 团
tui 推退腿
tun 吞屯
tuo 脱拖托妥拓
wa 挖娃瓦袜
wai 外歪
wan 完万玩晚碗弯湾挽
wang 王网往望忘汪亡妄
wei 为位未维伟围唯委卫味威微危伪尾慰违
wen 文问闻温稳纹蚊
weng 翁嗡
wo 我握窝卧
wu 五物务无午武舞误污屋吴吾伍雾
xi 西希习吸息悉洗喜系细戏夕惜稀溪熄膝
xia 下夏吓侠峡虾瞎霞
xian 先现线限县宪献险鲜闲弦嫌显
xiang 想向象项相香乡箱详祥橡
xiao 小笑效校消销晓肖萧硝
xie 些写谢协鞋斜携邪
xin 心新信辛欣锌薪
xing 行性星型兴刑形
xiong 兄雄熊匈
xiu 修休秀袖绣
xu 需须许序续徐虚蓄叙绪
xuan 选宣悬旋玄轩
xue 学雪血穴
xun 寻训迅巡询循旬
ya 压呀牙芽雅亚鸭
yan 严研言眼演烟延盐颜沿宴验厌燕艳
yang 样养阳洋央扬羊氧仰痒
yao 要药遥摇腰邀耀姚
ye 也业叶夜爷野液页
yi 一以已意义医仪移易艺益依亿疑遗抑
yin 因音引银饮隐印吟阴殷
ying 应英影营迎赢硬映鹰婴盈
yong 用永勇涌泳庸拥
you 有又由右友游优忧幽油尤邮
yu 于与语雨玉鱼余遇预育域欲羽宇愉渔
yuan 元远院愿员原圆源缘园
yue 月越约阅岳
yun 云运匀允孕韵蕴
za 杂砸
zai 在再载灾
zan 赞暂攒
zang 藏脏
zao 造早遭糟燥灶
ze 则责择泽
zen 怎
zeng 增曾赠
zha 扎炸渣眨
zhai 摘债宅窄
zhan 战占站展粘斩盏湛
zhang 张章掌障账丈仗胀
zhao 找照招赵兆罩爪
zhe 这者着折哲浙遮
zhen 真镇振阵珍诊枕贞
zheng 正政整证争征郑蒸睁
zhi 之知职直值指制治质至止只纸志智置执植殖旨
zhong 中种重众终忠钟肿
zhou 周州舟皱昼宙粥
zhu 主住助注著朱竹珠猪逐烛铸
zhua 抓
zhuan 转专砖赚
zhuang 装庄壮状撞
zhui 追坠
zhun 准
zhuo 桌捉卓浊酌
zi 子自字资紫仔姿滋咨
zong 总宗综踪纵
zou 走奏揍
zu 组祖足族阻租
zui 最罪醉嘴
zun 尊遵
zuo 作做坐左座昨佐
"""

_PINYIN: dict[str, str] = {}
for _line in _GROUPS.strip().splitlines():
    _syllable, _chars = _line.split(maxsplit=1)
    for _ch in _chars:
        _PINYIN[_ch] = _syllable

_SEPARATORS = set("-_ .　·/\\()（）")


def to_slug(name: str) -> str | None:
    """中文名转小写连字符 id。有不认识的字返回 None，不猜。"""
    parts: list[str] = []
    latin: list[str] = []
    for ch in (name or "").strip():
        if ch.isascii() and ch.isalnum():
            latin.append(ch.lower())
            continue
        if latin:
            parts.append("".join(latin))
            latin = []
        if ch in _SEPARATORS:
            continue
        syllable = _PINYIN.get(ch)
        if syllable is None:
            return None
        parts.append(syllable)
    if latin:
        parts.append("".join(latin))
    slug = "-".join(p for p in parts if p)
    return slug or None


def unknown_chars(name: str) -> list[str]:
    """列出没能转写的字，给前端提示用。"""
    return sorted(
        {
            ch
            for ch in (name or "").strip()
            if not ch.isascii()
            and ch not in _SEPARATORS
            and ch not in _PINYIN
        }
    )


if __name__ == "__main__":
    import sys

    for arg in sys.argv[1:]:
        print(f"{arg} -> {to_slug(arg)} | 未收录: {''.join(unknown_chars(arg))}")
