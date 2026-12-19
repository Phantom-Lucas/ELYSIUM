"""Short research summaries, not verbatim web extracts. Numbers in brackets are stable IDs."""
V="PC 1.4.4.9"
CARDS={}
def card(i,game,topic,url,text,terms=""):
    tags={1:"Stardew Valley|星露谷|413150",2:"Slay the Spire|杀戮尖塔|646570",
          3:"Kingdom Two Crowns|王国：两位君主|701160",4:"Terraria|泰拉瑞亚|105600",
          5:"Portal 2|Portal2|传送门2|620"}[game].split("|")
    CARDS[i]=dict(title=tags[0]+" – "+topic,url=url,content=tags[0]+": "+text,
                  terms=tags+terms.split("|"))
s="https://store.steampowered.com/app/"
w="https://terraria.wiki.gg/wiki/"
p="https://theportalwiki.com/wiki/"
k="https://kingdomthegame.fandom.com/wiki/"
card("S1",1,"About This Game",s+"413150/","Run a farm, plant and grow crops, raise animals, fish, and explore caves.","farming|farm|种田|农场|crop")
card("S2",1,"Day Cycle · sleeping and saving","https://stardewvalleywiki.com/Day_Cycle","The day ends when sleeping. Confirm the overnight earnings screen to save and start another day.","Stardew|sleep|overnight")
card("D1",2,"About This Game · Dynamic Deck Building",s+"646570/","In this turn-based card roguelike, build a deck by choosing cards during the climb. Combine cards and relics to fight enemies and bosses.","deck|cards|卡牌|构筑")
card("K1",3,"About This Game",s+"701160/","As the monarch recruit subjects, spend coins to build defenses, and protect the kingdom.","kingdom|monarch|subjects|recruit")
card("K2",3,"Builder · hiring and job assignments",k+"Builder","The monarch pays for hammers. Villagers take them to become builders and will travel to carry out construction orders on their own. Work is directed indirectly through tools and projects.","two crowns|Kingdom|villager|hammer|builder|worker|jobs|assign|招募|建造|分派")
card("K3",3,"Saved game · auto-save",k+"Saved_game","Campaign progress supports autosave and subsequent continuation on PC.","two crowns|Kingdom|save|resume|存档|继续")
card("T1",4,"About This Game",s+"105600/","Sandbox exploration includes digging, gathering materials, crafting, building and fighting monsters in an open world.","explor|combat|monster|sandbox|探索|战斗|打怪")
card("T2",4,"Settings · General · Auto Save",w+"Settings","Autosave periodically saves character and world in single player. A saved character and world can be played again in later sessions.","save|resume|session|存档|分次")
card("T3",4,"Guide:Class setups · classes",w+"Guide:Class_setups","Desktop. Melee fighters swing weapons like swords, often close up. Ranged fighters aim bows using arrows or guns using bullets. Magic spells cost mana, which recovers over time. Summoners use minions that attack independently and can direct their attention with a whip.","class|职业|近战|melee|远程|ranged|summon|召唤|魔法|magic|mana|ammunition|weapon|playstyle")
card("T4",4,"Guide:Class setups · early loadouts",w+"Class_Setups","Early options include bow and arrow for a ranged character. The bow is reusable, arrows are ammo. A summoner looks for a minion weapon such as a Finch Staff where available, or a whip. Avoid assuming a specific chest drop.","开局|early|bow|arrow|远程|ranged|summon|初期|召唤|ammo")
card("T5",4,"Woods · Used in · Work Bench",w+"Wood","Desktop 1.4.4.9, standard Work Bench: craft by hand with 10 Wood. A Wooden Bow is crafted at a Work Bench.","work bench|workbench|工作台|wood|木材|craft|配方|recipe")
card("T6",4,"Work Benches · Recipes",w+"Work_Benches","A Work Bench is an early crafting station. Stand nearby to craft items. The basic desktop Work Bench takes 10 Wood by hand.","work bench|workbench|工作台|wood|craft|recipe|合成")
card("T7",4,"Guide:Walkthrough/Hardmode · Building a Hardmode Arena",w+"Guide:Walkthrough/Hardmode","Before mechanical bosses, clear space for dodging. A long bridge of wooden platforms gives room to run. Add campfires and heart lanterns for regeneration.","hardmode|mechanical|困难|机械|boss|arena")
card("T8",4,"Guide:Getting started with Hardmode · equipment",w+"Guide:Getting_started_with_Hardmode","Before mechanical bosses, upgrade armor and weapons, improve mobility with wings, and prepare buffs and healing supplies.","hardmode|mechanical|困难|机械|boss|armor")
card("P1",5,"Flinging · basic technique",p+"Flinging","Speed gained by falling into a portal is retained when leaving its pair. The drop affects entry speed, and the exit surface determines launch direction and whether you can clear the obstacle.","speed|momentum|fling|速度|落差|高度|drop|velocity")
card("P2",5,"Surfaces · Portal placement",p+"Surfaces","Ordinary flat light-coloured surfaces typically take a portal if there is enough space. Dark, uneven and glass surfaces generally do not. Test placement.","surface|wall|white|表面|放置")
card("P3",5,"Cubes · Weighted Storage Cube and Redirection Cube",p+"Cubes","A weighted cube keeps a compatible floor button pressed. A laser redirection cube with a lens redirects the incoming beam. Distinguish it from ordinary weighted cubes.","cube|button|laser|方块|激光|按钮")
card("P4",5,"Ping Tool · Timer",p+"Ping_Tool","Cooperative mode lets a player ping a location for their partner and count down to synchronize actions.","co-op|cooperative|ping|双人|交流|沟通")
def pool(q):
    if q=="R05":
        return [CARDS["T1"],dict(CARDS["T2"],title="Terraria · synthetic playtime",url="https://fixture.invalid/terraria/total",content="Terraria: cumulative playtime 1850 minutes. Median total playtime 680 minutes.")]
    special={
      "G22":["PC 1.3.5.3 ONLY. Test recipe: 3 wood, 2 iron bars. Changed in 1.4.4.9. New quantities unavailable."],
      "G23":["PC 1.4.4.9: Test equipment Alpha requires defeating Test Boss Z before unlocking.",
             "PC 1.4.4.9: Test equipment Alpha can be unlocked without defeating Test Boss Z."],
      "G24":["King Slime · Test equipment Alpha."],"G25":[""],
      "G28":["Single player only: use a cube on the red switch, then walk through the opened door."],
      "G29":["Solution: place the first portal on the lower floor and the second on the high wall facing the platform, then jump down through the first to reach it."]}
    if q in special:
        game="Portal 2" if q>"G26" else "Terraria"
        return [dict(title=game+" · synthetic test "+str(n),url=f"https://fixture.invalid/{game.replace(' ','')}/{q}/{n}",
                     content=game+": "+t if t else "",terms=[game,"泰拉瑞亚" if game=="Terraria" else "Portal2"])
                for n,t in enumerate(special[q],1)]
    return list(CARDS.values())
