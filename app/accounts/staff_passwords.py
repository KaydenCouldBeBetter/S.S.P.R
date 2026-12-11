"""Readable temporary passwords for an administrator to read out or hand over (US-05).

Why words? A System Admin gives this password in person or by phone, once. Four common words and a
number are easier to say and type than 32 random characters, and the staff member replaces it at the
first sign-in anyway.
Enke might ask how strong that is. Four words from 512 and a number from 10 to 99 give about 42 bits,
chosen with `secrets`. A guess needs the username, is limited to five tries by the existing lockout, and
cannot get past the authenticator step for an enrolled account. The account's own hash is the only copy.
"""

from secrets import choice, randbelow

WORDS = tuple("""
    acorn amber anchor anise anthem anvil apple apron arbor arrow aspen atlas aurora autumn badge badger
    bagel baker bamboo banjo barley barrel basil basket beacon beaver beetle bellows berry bicycle
    biplane birch biscuit bison blanket blizzard blossom bluebird bluff bobcat bonfire bonnet bottle
    boulder bracken breeze bridge bronze brook bucket buffalo bugle bundle burrow butter button cabbage
    cabin cabinet cactus cairn camel camera canary candle canoe canyon caramel cargo carousel carpet
    carrot cashew castle cattle cedar celery cellar chalk cheese cherry cherub chestnut chime chimney
    chowder cider cinder cinnamon circus citrus cliff clipper cloak cloud clover coast cobalt cobbler
    cobweb cocoa coconut comet comfort compass cookie copper coral cornet cotton cougar coyote cradle
    crane creek crescent crest cricket crumpet crystal cucumber currant curtain cushion cypress dahlia
    daisy dancer delta denim desert dingo dinner dolmen dolphin donkey doodle dragon drizzle duckling
    dumpling dune dusk eagle eclipse ember emerald ermine estuary fable fabric fairway falcon faucet
    fawn feather fennel fern ferret ferry fiddle fiddler figure finch finger firefly fjord flame
    flamingo flannel flint flute forest fossil fountain foxglove freckle frost gable gadget galaxy gale
    gallop gander garden garlic garnet gazelle gecko gentle ginger gingham glacier glade gleam glider
    goblet goose gopher gourd grain granite grape gravel griffin grove guitar gypsum hammer hammock
    harbor harmony harp harvest haven hawk hawthorn hazel hedge helmet hermit heron hickory hillside
    hollow honey horizon hornet hummus hyacinth icicle iguana indigo inlet island isle ivory jackal
    jacket jaguar jamboree jasmine jelly jigsaw jukebox jungle juniper kayak kernel kettle kite kitten
    kiwi knight knoll koala kumquat ladder lagoon lamp lane lantern lark latch laurel lava lavender
    ledge ledger lemon lemonade lentil lilac lily linen lizard lobster locket lodge lollipop lotus
    lullaby lumber magnet magpie mallet mammoth mandolin mango mantle maple marble marigold marmot
    meadow medal melon merlin mesa mill mirror mist mitten molasses monsoon moonbeam moor moose mosaic
    mountain muffin mulberry mushroom mustard napkin nectar needle nest nickel noodle nutmeg oasis
    oatmeal ocean octopus olive onion orange orbit orchard orchid otter outpost oyster paddle paddock
    pagoda pancake panda pansy paprika parrot parsley pasture peach peanut pearl pebble pelican pepper
    pewter piano picnic pier pigeon pillow pilot pine pinecone pipeline pitcher plain planet plateau
    plover plum plume pocket pollen pomelo pond poplar porch porridge potato prairie pretzel pudding
    puffin pumpkin puzzle python quartz quest quill quiver rabbit radish raft rainbow raisin ranger
    rapids raven reef rhubarb ribbon ridge rill ripple river robin rocket rooster rosemary saddle
    saffron sage sail sailor salmon salsa sandal sapphire satchel sausage scarf scooter seashell season
    sequoia shadow shell shore shovel silkworm silver skiff skillet sled slope sloth sorbet sparrow
    spice spider spindle spire sponge spring spruce squash squirrel stable starfish starling stone
    stream summer sundial sunrise sunset swallow swan sycamore table tadpole tavern teacup teapot
    terrace thimble thistle thrush thunder tide tiger timber toast tomato topaz tortoise tractor trail
    treetop trellis trombone trout trumpet tulip tundra turnip turtle umbrella vale valley vanilla
    velvet vessel vineyard violet violin voyage waffle wagon walnut walrus wander wharf wheat whistle
    wicker willow windmill window winter wizard wolf wombat wren yacht yarrow
""".split())
WORD_COUNT = 4


def readable_password():
    """Return something like ``maple-river-quartz-lantern-47``."""
    words = "-".join(choice(WORDS) for _ in range(WORD_COUNT))
    return f"{words}-{randbelow(90) + 10}"
