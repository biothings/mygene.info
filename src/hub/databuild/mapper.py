import biothings.hub.databuild.mapper as mapper
import gridfs
from biothings.utils.common import dump2gridfs, loadobj


class EntrezRetired2Current(mapper.IDBaseMapper):

    def __init__(self, db_provider, *args, **kwargs):
        super(EntrezRetired2Current, self).__init__(*args, **kwargs)
        self.db_provider = db_provider

    def load(self):
        if self.map is None:
            # this is a whole dict containing all entrez _id, wether it's a current or retired one.
            # it means most of the data has assoction with same _id as key and as value. It consumes memory
            # but it's a way to know the entrez perimeter (what entrez _ids exist and should be considered
            self.map = loadobj(("ncbi_gene_info__geneid_d.pyobj", self.db_provider()), mode="gridfs")

    def process(self, *args, **kwargs):
        raise UserWarning("Don't call me, please")


class Ensembl2Entrez(mapper.IDBaseMapper):
    """
    Mapper to convert ensembl _id to entrez type id.

    Building the map needs every entrez gene id in memory (~13 GB), so it's done once per
    build, by prepare(). Merge workers only load the resulting map (~1.6 GB).
    """

    GENEID_FILE = "ncbi_gene_info__geneid_d.pyobj"
    ENSEMBL_FILES = [
        "ensembl_metazoa_gene__2entrezgene_list.pyobj",
        "ensembl_protists_gene__2entrezgene_list.pyobj",
        "ensembl_fungi_gene__2entrezgene_list.pyobj",
        "ensembl_plant_gene__2entrezgene_list.pyobj",
        "ensembl_gene__2entrezgene_list.pyobj",
    ]
    MAP_FILE = "ensembl2entrez__map.pyobj"

    def __init__(self, db_provider, retired2current, *args, **kwargs):
        super(Ensembl2Entrez, self).__init__("ensembl2entrez", *args, **kwargs)
        self.db_provider = db_provider
        self.retired2current = retired2current

    def prepare(self):
        """Build the map and store it in GridFS, unless the stored one is up to date."""
        # threaded workers all use this object, which outlives the build: don't keep the last build's map
        self.map = None
        db = self.db_provider()
        fs = gridfs.GridFS(db)
        # upload dates of the files the map is made from
        version = {fn: fs.get(fn).upload_date for fn in [self.GENEID_FILE] + self.ENSEMBL_FILES}
        if fs.exists(self.MAP_FILE) and loadobj((self.MAP_FILE, db), mode="gridfs")[0] == version:
            return

        self.retired2current.load()
        ensembl2entrez = {}
        for li in self.ENSEMBL_FILES:
            # filter out those deprecated entrez gene ids
            for ensembl_id, entrez_id in loadobj((li, db), mode="gridfs"):
                entrez_id = int(entrez_id)
                if entrez_id in self.retired2current:
                    ensembl2entrez[ensembl_id] = self.retired2current.translate(entrez_id)
        self.retired2current.map = None  # free it, only the final map is needed now

        # also removes chunks left behind if a previous run was killed while saving
        fs.delete(self.MAP_FILE)
        dump2gridfs((version, ensembl2entrez), self.MAP_FILE, db)

    def load(self):
        if self.map is None:
            _, self.map = loadobj((self.MAP_FILE, self.db_provider()), mode="gridfs")


class Ensembl2EntrezRoot(mapper.IDBaseMapper):
    """
    Mapper to select ensembl documents. Those whose _id can be translated
    to entrez are discarded, ensembl-only documents are the only ones kept.
    """

    def __init__(self, ensembl2entrez, *args, **kwargs):
        super(Ensembl2EntrezRoot, self).__init__("ensembl", *args, **kwargs)
        self.ensembl2entrez = ensembl2entrez

    def load(self):
        # this mapper strictly use the same mapping dict as its base class
        if self.map is None:
            self.ensembl2entrez.load()
            self.map = self.ensembl2entrez.map

    def process(self, docs, key_to_convert="_id", **kwargs):
        """
        we want to force translation, not defaulting to ensembl if no match
        so, if there's a match, it means ensembl doc can be converted so it means
        we're not interested in keeping this doc since it's already there as a ncbi_gene_info
        Note: it's not really a conversion is this case, it's a filter, we're filtering out
        convertible docs to only keep ensembl docs
        """
        for doc in docs:
            _new = self.translate(doc[key_to_convert], transparent=False)
            if _new:
                continue  # already as ncbi_gene_info
            else:
                yield doc  # return original
