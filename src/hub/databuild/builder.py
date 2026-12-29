import biothings.hub.databuild.builder as builder
import biothings.utils.mongo as mongo
from biothings.hub import BUILDER_CATEGORY


class MyGeneDataBuilder(builder.DataBuilder):
    """
    MyGene.info specific data builder, computing custom statistics
    about Ensembl-to-Entrez mapping.
    """

    def merge_order(self, other_sources):
        self.logger.info("Other sources: %s", other_sources)
        # Priority list of sources to merge from highest to lowest
        # we need ensembl_acc to be merged last since other ensembl sources can upsert wrong data if they are merged after ensembl_acc
        priority = [
            "ensembl_acc"
        ]
        # Reverse list b/c sources are upserted so highest priority needs to be merged last
        for source in reversed(priority):
            other_sources.append(other_sources.pop(other_sources.index(source)))
        self.logger.info("This is the merge order: %s", other_sources)
        return other_sources

    async def merge_sources(self, source_names, steps=("merge", "post"), batch_size=100000, ids=None, job_manager=None):
        if "merge" in steps:
            # build the ensembl2entrez map once, in a single process, before any merge batch needs it
            self.logger.info("Preparing the ensembl2entrez map")
            pinfo = self.get_pinfo()
            pinfo["step"] = "ensembl2entrez-map"
            job = await job_manager.defer_to_process(pinfo, self.mappers["ensembl2entrez"].prepare)
            try:
                await job
            except Exception as e:
                self.logger.exception("Failed preparing the ensembl2entrez map: %s", e)
                raise
        try:
            return await super().merge_sources(
                source_names, steps=steps, batch_size=batch_size, ids=ids, job_manager=job_manager
            )
        finally:
            # threaded workers load the map in this object: free it
            self.mappers["ensembl2entrez"].map = None

    def get_predicates(self):
        def no_other_merge_job_for_ensembl_gene(job_manager):
            """
            ensembl to entrez ID conversion can produce duplicates
            which are not handled by mongo as upserts and produce duplicated
            errors. For this datasource in particular, we allow only one merge job
            """
            return (
                len(
                    [
                        j
                        for j in job_manager.jobs.values()
                        if j["category"] == BUILDER_CATEGORY
                        and (
                            j["step"] == "ensembl_gene"
                            or j["step"] == "ensembl_metazoa_gene"
                            or j["step"] == "ensembl_protists_gene"
                            or j["step"] == "ensembl_fungi_gene"
                            or j["step"] == "ensembl_plant_gene"
                        )
                    ]
                )
                == 0
            )

        preds = super().get_predicates()
        preds.append(no_other_merge_job_for_ensembl_gene)
        return preds

    def generate_document_query(self, src_name):
        """Root documents are created according to species list"""
        _query = None
        if src_name in self.get_root_document_sources():
            if "species" in self.build_config:
                _query = {"taxid": {"$in": list(map(int, self.build_config["species"]))}}
            elif "species_to_exclude" in self.build_config:
                _query = {"taxid": {"$nin": list(map(int, self.build_config["species_to_exclude"]))}}
            else:
                _query = None
        if _query:
            self.logger.debug("Source '%s' requires custom query: '%s'" % (src_name, _query))
        return _query

    def document_cleaner(self, src_name, *args, **kwargs):
        # only root sources document can keep their taxid
        if src_name in self.get_root_document_sources():
            return None
        else:
            return cleaner

    def post_merge(self, source_names, batch_size, job_manager):
        tgt = mongo.get_target_db()[self.target_name]
        # background=true or it'll lock the whole database...
        self.logger.info("Indexing 'taxid'")
        tgt.create_index("taxid", background=True)
        self.logger.info("Indexing 'entrezgene'")
        tgt.create_index("entrezgene", background=True)

    def get_stats(self, sources, job_manager):
        self.stats = super(MyGeneDataBuilder, self).get_stats(sources, job_manager)
        # enrich with some specific mygene counts, specially regarding ensembl vs. entrez
        tgt = mongo.get_target_db()[self.target_name]
        self.stats["total_genes"] = tgt.estimated_document_count()
        # entrez genes are digits only (also, don't count ncbi_gene_info collection,
        # because tgt can be a subset, we have to work with the merged collection)
        self.logger.debug("Counting 'total_entrez_genes'")
        entrez_cnt = tgt.count_documents({"entrezgene": {"$exists": 1}})
        self.stats["total_entrez_genes"] = entrez_cnt
        # ensembl genes aount are taken from :
        # 1. "ensembl" field, but it can a list => use aggregation.
        #    Note: "ensembl.0" means first element of the list, so it implicitely
        #    select doc with a list. Finally, filtering with {$type:"array"} doesn't work because
        #    mongo filters this on the most inner field (that's weird, but it is what is it...)
        # 2. when document is root doc coming from ensembl_gene collection without a "ensembl" key ("orphan")
        # Note: we can't create a sparce or conditional index to help querying "ensembl"
        # because data is too long for an index key, and "hashed" mode doesn't work because list aren't supported
        # Queries are gonna use colscan strategy...
        self.logger.debug("Counting 'total_ensembl_genes'")
        res = tgt.aggregate(
            [
                {"$match": {"ensembl.0": {"$exists": True}}},
                {"$project": {"num_gene": {"$size": "$ensembl"}}},
                {"$group": {"_id": None, "sum": {"$sum": "$num_gene"}}},
            ]
        )
        try:
            list_count = next(res)["sum"]
        except StopIteration:
            list_count = 0
        object_count = tgt.count_documents({"ensembl": {"$type": "object"}})
        orphan_count = tgt.count_documents({"_id": {"$regex": """\\w"""}, "ensembl": {"$exists": 0}})
        total_ensembl_genes = list_count + object_count + orphan_count
        self.stats["total_ensembl_genes"] = total_ensembl_genes
        # this one can't be computed from merged collection, and is only valid when build
        # involves all data (no filter, no subset)
        self.logger.debug("Counting 'total_ensembl_genes_mapped_to_entrez'")
        # this one is similar to total_ensembl_genes except we cross with entrezgene (ie. so they're mapped)
        try:
            list_count = next(
                tgt.aggregate(
                    [
                        {"$match": {"$and": [{"ensembl.0": {"$exists": True}}, {"entrezgene": {"$exists": 1}}]}},
                        {"$project": {"num_gene": {"$size": "$ensembl"}}},
                        {"$group": {"_id": None, "sum": {"$sum": "$num_gene"}}},
                    ]
                )
            )["sum"]
        except StopIteration:
            list_count = 0
        object_count = tgt.count_documents({"$and": [{"ensembl": {"$type": "object"}}, {"entrezgene": {"$exists": 1}}]})
        mapped = list_count + object_count
        self.stats["total_ensembl_genes_mapped_to_entrez"] = mapped
        # ensembl gene contains letters (if it wasn't, it means it would only contain digits
        # so it would be an entrez gene (\\D = non-digits, can't use \\w as a digit *is* a letter)
        self.logger.debug("Counting 'total_ensembl_only_genes'")
        ensembl_unmapped = tgt.count_documents({"_id": {"$regex": """\\D"""}})
        self.stats["total_ensembl_only_genes"] = ensembl_unmapped
        self.logger.debug("Counting 'total_species'")
        self.stats["total_species"] = len(tgt.distinct("taxid"))

        return self.stats


def cleaner(doc):
    doc.pop("taxid", None)
    return doc
