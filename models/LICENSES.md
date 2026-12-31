# The models and who made them

| File | What it does | From | Licence |
| --- | --- | --- | --- |
| yunet.onnx | finds faces | OpenCV Zoo | MIT |
| retinaface_mnet_v2.onnx | checks each face and its points | github.com/yakhyo/retinaface-pytorch, file from huggingface.co/yakhyo/uniface-weights | MIT |
| sface.onnx | what a face looks like | OpenCV Zoo | Apache-2.0 |
| edgeface_base.onnx | what a face looks like | github.com/otroshi/edgeface (Idiap), file from huggingface.co/yakhyo/uniface-weights | BSD-3-Clause |

Only with ANIME=1, in the folder anime:

| File | What it does | From | Licence |
| --- | --- | --- | --- |
| faces.onnx | finds drawn faces | huggingface.co/deepghs/anime_face_detection | MIT |
| tagger.onnx, tagger-head.npy, tagger-names.json, strangers-seen.npy | knows characters by name, and how alike two pictures look | huggingface.co/opoeci6/vblis-anime-characters, made from SmilingWolf's WD ViT tagger v3 | Apache-2.0 |
| ccip.onnx, strangers.npy | says whether two drawn faces are the same character | huggingface.co/deepghs/ccip_onnx | OpenRAIL |

The tagger and CCIP are changed: get_models.py makes them smaller, for smaller pictures and with 8-bit numbers.

Apache-2.0 is in Apache-2.0.txt. OpenRAIL means that everybody may use, change and pass on a model, but not to break the law or to harm people
(https://huggingface.co/blog/open_rail). That also goes for the changed file.

Idiap's own page on Hugging Face says CC BY-NC-SA 4.0 for the same EdgeFace model. Both allow sharing it for free with credit; ask Idiap before anybody earns money with it.

EdgeFace notice, which has to travel with the file:

    BSD 3-Clause License
    Copyright (c) 2024, Anjith George, Christophe Ecabert, Hatef Otroshi Shahreza, Ketan Kotwal, Sébastien Marcel
    Idiap Research Institute, Martigny 1920, Switzerland.

    Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following
    conditions are met: 1. Redistributions of source code must retain the above copyright notice, this list of conditions and the
    following disclaimer. 2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and
    the following disclaimer in the documentation and/or other materials provided with the distribution. 3. Neither the name of the
    copyright holder nor the names of its contributors may be used to endorse or promote products derived from this software without
    specific prior written permission.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT
    NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL
    THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
    (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
    INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE
    OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

Cast and photos: TVmaze (CC BY-SA), Wikidata (CC0). Characters: AniList. Subtitles are only read to count names, never shown or kept.
With a key also TMDB: This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB. Their terms don't allow
use in connection with machine learning without asking them: see ../README.md.
